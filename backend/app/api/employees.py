"""Employee records: directory, profile (with encrypted sensitive fields), position assignment,
history, photo and links to secured archive documents.

Sensitive fields (national id, birth date, address, emergency contact) are encrypted at rest;
only a keyed hash (uniqueness) and the last four digits are queryable. They are returned in
clear only to holders of employees.view_sensitive in the employee's scope, and every such view
is audited.
"""
from __future__ import annotations

import re
from datetime import date, timedelta

from fastapi import APIRouter, Depends, File, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import or_, select

from ..core import files as fstore
from ..core import signals
from ..core.context import Ctx, get_ctx
from ..core.crypto import decrypt_field, encrypt_field, keyed_hash
from ..core.errors import Conflict, Forbidden, NotFound, Validation
from ..models import (Document, Employee, EmployeeDocument, EmployeeHistory, EmployeePosition, OrgRelation, OrgUnit,
                      Position, StoredFile, User)
from ..services import doc_access
from .common import Page, iso, level_brief, level_map, like, row, unit_names, user_names
from .org import can_in_scope, emp_briefs, require_in_scope

router = APIRouter(prefix="/employees", tags=["employees"])

SENSITIVE = ("national_id", "birth_date", "address", "emergency_contact")
ENC_COLUMNS = ("national_id_enc", "national_id_hash", "national_id_last4", "birth_date_enc", "address_enc",
               "emergency_contact_enc", "photo_file_id")
EMPLOYMENT_STATUSES = ("active", "on_leave", "suspended", "resigned", "terminated", "retired")
DOC_KINDS = ("cv", "qualification", "contract", "employment", "decision", "delegation", "other")
PHOTO_EXT = ("png", "jpg", "jpeg", "webp")
MASK = "••••"


# ------------------------------------------------------------------ helpers ---
def can_view_employee(ctx: Ctx, emp: Employee) -> bool:
    if ctx.employee is not None and ctx.employee.id == emp.id:
        return True
    return can_in_scope(ctx, "employees.view", emp.primary_org_unit_id)


def load_employee(ctx: Ctx, eid: str, perm: str | None = None) -> Employee:
    emp = ctx.db.get(Employee, eid)
    if not emp:
        raise NotFound()
    if not can_view_employee(ctx, emp):
        ctx.deny("perm:employees.view", "employee", eid)
        raise NotFound()
    if perm:
        require_in_scope(ctx, perm, emp.primary_org_unit_id, "employee", emp.id)
    return emp


def can_view_sensitive(ctx: Ctx, emp: Employee) -> bool:
    return can_in_scope(ctx, "employees.view_sensitive", emp.primary_org_unit_id)


def _masked(emp: Employee) -> dict:
    return {"national_id": f"{MASK}{emp.national_id_last4}" if emp.national_id_last4 else None,
            "birth_date": MASK if emp.birth_date_enc else None, "address": MASK if emp.address_enc else None,
            "emergency_contact": MASK if emp.emergency_contact_enc else None}


def _clear(emp: Employee) -> dict:
    return {"national_id": decrypt_field(emp.national_id_enc), "birth_date": decrypt_field(emp.birth_date_enc),
            "address": decrypt_field(emp.address_enc), "emergency_contact": decrypt_field(emp.emergency_contact_enc)}


def employee_brief(db, items: list[Employee]) -> list[dict]:
    pos = {p.id: p for p in db.execute(select(Position).where(Position.id.in_({e.primary_position_id for e in items if e.primary_position_id}))).scalars()} \
        if items else {}
    units = unit_names(db, [e.primary_org_unit_id for e in items])
    accounts = {u.employee_id: u for u in db.execute(select(User).where(User.employee_id.in_([e.id for e in items]))).scalars()} if items else {}
    out = []
    for e in items:
        p, u = pos.get(e.primary_position_id), accounts.get(e.id)
        out.append({"id": e.id, "employee_no": e.employee_no, "full_name_ar": e.full_name_ar, "full_name_en": e.full_name_en,
                    "unit_id": e.primary_org_unit_id, "unit_name": units.get(e.primary_org_unit_id),
                    "position_id": e.primary_position_id, "position_title": p.title_ar if p else None,
                    "employment_status": e.employment_status, "contract_type": e.contract_type, "email": e.email,
                    "phone": e.phone, "hire_date": iso(e.hire_date), "has_photo": bool(e.photo_file_id), "is_demo": e.is_demo,
                    "user": {"id": u.id, "username": u.username, "status": u.status} if u else None})
    return out


def _sensitive_values(data: dict) -> dict:
    """Validate + encrypt the sensitive subset of `data` into column values."""
    out = {}
    if "national_id" in data:
        nid = (data["national_id"] or "").strip()
        if nid:
            if not re.fullmatch(r"\d{14}", nid):
                raise Validation("الرقم القومي يجب أن يتكون من 14 رقمًا")
            out.update(national_id_enc=encrypt_field(nid), national_id_hash=keyed_hash(nid), national_id_last4=nid[-4:])
        else:
            out.update(national_id_enc=None, national_id_hash=None, national_id_last4=None)
    if "birth_date" in data:
        out["birth_date_enc"] = encrypt_field(data["birth_date"].isoformat()) if data["birth_date"] else None
    for k in ("address", "emergency_contact"):
        if k in data:
            out[f"{k}_enc"] = encrypt_field((data[k] or "").strip() or None)
    return out


def _check_unique(db, data: dict, cols: dict, emp: Employee | None = None) -> None:
    def taken(cond):
        q = select(Employee.id).where(cond)
        if emp is not None:
            q = q.where(Employee.id != emp.id)
        return db.execute(q).first() is not None
    if data.get("employee_no") and taken(Employee.employee_no == data["employee_no"]):
        raise Conflict("الرقم الوظيفي مستخدم")
    if cols.get("national_id_hash") and taken(Employee.national_id_hash == cols["national_id_hash"]):
        raise Conflict("الرقم القومي مسجل لموظف آخر", "duplicate_national_id")


def _check_refs(db, data: dict) -> None:
    if data.get("employment_status") and data["employment_status"] not in EMPLOYMENT_STATUSES:
        raise Validation("الحالة الوظيفية غير صالحة", {"allowed": EMPLOYMENT_STATUSES})
    unit_id = data.get("primary_org_unit_id")
    if unit_id:
        unit = db.get(OrgUnit, unit_id)
        if not unit or unit.status == "archived":
            raise Validation("الوحدة التنظيمية غير موجودة أو مؤرشفة")
    if data.get("primary_position_id"):
        p = db.get(Position, data["primary_position_id"])
        if not p or p.status == "archived":
            raise Validation("المنصب غير موجود أو مؤرشف")
        if unit_id and p.org_unit_id != unit_id:
            raise Validation("المنصب لا يتبع الوحدة المحددة")


def _audit_view(data: dict) -> dict:
    """Audit-safe copy: sensitive values are never written to the log."""
    return {k: (MASK if k in SENSITIVE and v else iso(v)) for k, v in data.items()}


def profile(ctx: Ctx, emp: Employee) -> dict:
    db = ctx.db
    sensitive = can_view_sensitive(ctx, emp)
    d = row(emp, exclude=ENC_COLUMNS)
    d.update(_clear(emp) if sensitive else _masked(emp))
    d["sensitive_visible"] = sensitive
    d["has_photo"] = bool(emp.photo_file_id)
    brief = emp_briefs(db, [emp.id]).get(emp.id, {})
    d.update(unit_name=brief.get("unit_name"), position_title=brief.get("position_title"), admin_level=brief.get("admin_level"))
    acct = db.execute(select(User).where(User.employee_id == emp.id)).scalar_one_or_none()
    d["user"] = {"id": acct.id, "username": acct.username, "status": acct.status} if acct else None
    mgr = db.execute(select(OrgRelation.party_b_id).where(OrgRelation.party_a_id == emp.id, OrgRelation.status == "active",
                                                          OrgRelation.relation_type == "administrative_reporting")).first()
    d["direct_manager"] = emp_briefs(db, [mgr[0]]).get(mgr[0]) if mgr else None
    d["positions"] = assignments_out(db, db.execute(select(EmployeePosition).where(EmployeePosition.employee_id == emp.id)
                                                    .order_by(EmployeePosition.start_date.desc())).scalars().all())
    d["permissions"] = {"edit": can_in_scope(ctx, "employees.edit", emp.primary_org_unit_id), "view_sensitive": sensitive,
                        "manage_documents": can_in_scope(ctx, "employees.manage_documents", emp.primary_org_unit_id)}
    return d


def assignments_out(db, items: list[EmployeePosition]) -> list[dict]:
    pos = {p.id: p for p in db.execute(select(Position).where(Position.id.in_({a.position_id for a in items}))).scalars()} if items else {}
    units = unit_names(db, [a.org_unit_id for a in items])
    today = date.today()
    return [{**row(a), "position_title": pos[a.position_id].title_ar if a.position_id in pos else None,
             "unit_name": units.get(a.org_unit_id), "current": a.start_date <= today and (a.end_date is None or a.end_date >= today)}
            for a in items]


# --------------------------------------------------------------- directory ----
@router.get("")
def list_employees(ctx: Ctx = Depends(get_ctx), page: Page = Depends(), q: str | None = None, unit_id: str | None = None,
                   include_subunits: bool = True, status: str | None = None, contract_type: str | None = None):
    ctx.require("employees.view")
    stmt = select(Employee).order_by(Employee.full_name_ar)
    units = ctx.units_for("employees.view")
    if units is not None:
        conds = [Employee.primary_org_unit_id.in_(units)]
        if ctx.employee is not None:
            conds.append(Employee.id == ctx.employee.id)
        stmt = stmt.where(or_(*conds))
    if unit_id:
        stmt = stmt.where(Employee.primary_org_unit_id.in_(ctx.org.subtree(unit_id) if include_subunits else {unit_id}))
    if status:
        stmt = stmt.where(Employee.employment_status == status)
    if contract_type:
        stmt = stmt.where(Employee.contract_type == contract_type)
    if q:
        pat = like(q)
        conds = [Employee.full_name_ar.ilike(pat), Employee.full_name_en.ilike(pat), Employee.employee_no.ilike(pat),
                 Employee.email.ilike(pat), Employee.phone.ilike(pat)]
        if re.fullmatch(r"\d{14}", q.strip()) and ctx.can_any_scope("employees.view_sensitive"):
            conds.append(Employee.national_id_hash == keyed_hash(q.strip()))  # exact match only, never a partial scan
        stmt = stmt.where(or_(*conds))
    rows_, total = page.apply(ctx.db, stmt)
    return page.wrap(employee_brief(ctx.db, [r[0] for r in rows_]), total)


@router.get("/{eid}")
def get_employee(eid: str, ctx: Ctx = Depends(get_ctx)):
    emp = load_employee(ctx, eid)
    out = profile(ctx, emp)
    if out["sensitive_visible"] and any(out.get(k) for k in SENSITIVE):
        ctx.audit("employee.view_sensitive", "employee", emp.id, new={"fields": [k for k in SENSITIVE if out.get(k)]})
        ctx.commit()
    return out


# ----------------------------------------------------------- create / edit ----
class EmployeeIn(BaseModel):
    employee_no: str = Field(min_length=1, max_length=40)
    full_name_ar: str = Field(min_length=2, max_length=190)
    full_name_en: str | None = Field(default=None, max_length=190)
    national_id: str | None = Field(default=None, max_length=20)
    birth_date: date | None = None
    gender: str | None = Field(default=None, pattern="^(male|female)$")
    address: str | None = Field(default=None, max_length=1000)
    emergency_contact: str | None = Field(default=None, max_length=500)
    phone: str | None = Field(default=None, max_length=40)
    email: str | None = Field(default=None, max_length=190, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    hire_date: date | None = None
    contract_type: str | None = Field(default=None, max_length=40)
    employment_status: str = "active"
    work_location: str | None = Field(default=None, max_length=190)
    job_grade: str | None = Field(default=None, max_length=40)
    primary_org_unit_id: str | None = None
    primary_position_id: str | None = None
    responsibilities: str | None = None


class EmployeeUpdate(BaseModel):
    employee_no: str | None = Field(default=None, min_length=1, max_length=40)
    full_name_ar: str | None = Field(default=None, min_length=2, max_length=190)
    full_name_en: str | None = Field(default=None, max_length=190)
    national_id: str | None = Field(default=None, max_length=20)
    birth_date: date | None = None
    gender: str | None = Field(default=None, pattern="^(male|female)$")
    address: str | None = Field(default=None, max_length=1000)
    emergency_contact: str | None = Field(default=None, max_length=500)
    phone: str | None = Field(default=None, max_length=40)
    email: str | None = Field(default=None, max_length=190, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    hire_date: date | None = None
    contract_type: str | None = Field(default=None, max_length=40)
    employment_status: str | None = None
    work_location: str | None = Field(default=None, max_length=190)
    job_grade: str | None = Field(default=None, max_length=40)
    responsibilities: str | None = None
    reason: str | None = Field(default=None, max_length=2000)


@router.post("")
def create_employee(body: EmployeeIn, ctx: Ctx = Depends(get_ctx)):
    db = ctx.db
    data = body.model_dump()
    if data["primary_position_id"] and not data["primary_org_unit_id"]:
        p = db.get(Position, data["primary_position_id"])
        data["primary_org_unit_id"] = p.org_unit_id if p else None
    require_in_scope(ctx, "employees.create", data["primary_org_unit_id"], "employee", None)
    sens = {k: data.pop(k) for k in SENSITIVE}
    if any(sens.values()):
        require_in_scope(ctx, "employees.view_sensitive", data["primary_org_unit_id"], "employee", None)
    _check_refs(db, data)
    cols = _sensitive_values({k: v for k, v in sens.items() if v})
    _check_unique(db, data, cols)
    emp = Employee(**data, **cols, created_by=ctx.uid)
    db.add(emp)
    db.flush()
    start = emp.hire_date or date.today()
    if emp.primary_position_id:
        db.add(EmployeePosition(employee_id=emp.id, position_id=emp.primary_position_id, org_unit_id=emp.primary_org_unit_id,
                                start_date=start, created_by=ctx.uid, source_ref="التعيين"))
    db.add(EmployeeHistory(employee_id=emp.id, event_type="hire", title="تسجيل الموظف / التعيين", effective_date=start,
                           details={"unit_id": emp.primary_org_unit_id, "position_id": emp.primary_position_id}, recorded_by=ctx.uid))
    signals.emit(db, "employee.created", {"employee_id": emp.id, "employee_no": emp.employee_no, "unit_id": emp.primary_org_unit_id})
    ctx.audit("employee.create", "employee", emp.id, new=_audit_view({**data, **sens}))
    ctx.commit()
    return profile(ctx, emp)


@router.put("/{eid}")
def update_employee(eid: str, body: EmployeeUpdate, ctx: Ctx = Depends(get_ctx)):
    db = ctx.db
    emp = load_employee(ctx, eid, "employees.edit")
    data = body.model_dump(exclude_unset=True)
    reason = data.pop("reason", None)
    sens = {k: data.pop(k) for k in SENSITIVE if k in data}
    if sens and not can_view_sensitive(ctx, emp):
        ctx.deny("perm:employees.view_sensitive", "employee", emp.id)
        raise Forbidden("تعديل البيانات الحساسة يتطلب صلاحية البيانات الحساسة للموظفين", details={"permission": "employees.view_sensitive"})
    changes = {k: v for k, v in data.items() if getattr(emp, k) != v}
    if not changes and not sens:
        raise Validation("لا توجد تغييرات")
    _check_refs(db, changes)
    cols = _sensitive_values(sens)
    _check_unique(db, changes, cols, emp)
    old = {k: iso(getattr(emp, k)) for k in changes}
    old.update({k: MASK for k in sens})
    for k, v in {**changes, **cols}.items():
        setattr(emp, k, v)
    if "employment_status" in changes:
        db.add(EmployeeHistory(employee_id=emp.id, event_type="status_change", title="تغيير الحالة الوظيفية",
                               details={"from": old["employment_status"], "to": changes["employment_status"], "reason": reason},
                               effective_date=date.today(), recorded_by=ctx.uid))
    if "responsibilities" in changes:
        db.add(EmployeeHistory(employee_id=emp.id, event_type="responsibility_change", title="تعديل المسؤوليات",
                               details={"reason": reason}, effective_date=date.today(), recorded_by=ctx.uid))
    other = [k for k in list(changes) + list(sens) if k not in ("employment_status", "responsibilities")]
    if other:
        db.add(EmployeeHistory(employee_id=emp.id, event_type="data_change", title="تحديث بيانات الموظف",
                               details={"fields": other, "reason": reason}, effective_date=date.today(), recorded_by=ctx.uid))
    signals.emit(db, "employee.updated", {"employee_id": emp.id, "fields": sorted(list(changes) + list(sens))})
    ctx.audit("employee.update", "employee", emp.id, old=old, new=_audit_view({**changes, **sens}), reason=reason)
    ctx.commit()
    return profile(ctx, emp)


# ------------------------------------------------------- position assignment --
class AssignIn(BaseModel):
    position_id: str
    start_date: date
    assignment_type: str = Field(default="permanent", pattern="^(permanent|acting|secondment|assignment)$")
    is_primary: bool = True
    event_type: str | None = Field(default=None, pattern="^(transfer|promotion|position_change|assignment)$")
    source_ref: str | None = Field(default=None, max_length=190)
    reason: str | None = Field(default=None, max_length=2000)


@router.post("/{eid}/assign-position")
def assign_position(eid: str, body: AssignIn, ctx: Ctx = Depends(get_ctx)):
    """Ends the current primary assignment the day before `start_date` and opens the new one (history is never deleted)."""
    db = ctx.db
    emp = load_employee(ctx, eid, "employees.edit")
    pos = db.get(Position, body.position_id)
    if not pos or pos.status == "archived":
        raise Validation("المنصب غير موجود أو مؤرشف")
    require_in_scope(ctx, "employees.edit", pos.org_unit_id, "employee", emp.id)
    old_pos = db.get(Position, emp.primary_position_id) if emp.primary_position_id else None
    old_unit = emp.primary_org_unit_id
    ended = []
    if body.is_primary:
        if emp.primary_position_id == pos.id:
            raise Conflict("الموظف يشغل هذا المنصب بالفعل")
        current = db.execute(select(EmployeePosition).where(
            EmployeePosition.employee_id == emp.id, EmployeePosition.is_primary.is_(True),
            or_(EmployeePosition.end_date.is_(None), EmployeePosition.end_date >= body.start_date))).scalars().all()
        for ep in current:
            if ep.start_date >= body.start_date:
                raise Validation("تاريخ بدء التعيين الجديد يجب أن يكون بعد تاريخ بدء التعيين الحالي")
            ep.end_date = body.start_date - timedelta(days=1)
            ended.append(ep.id)
    ep = EmployeePosition(employee_id=emp.id, position_id=pos.id, org_unit_id=pos.org_unit_id, assignment_type=body.assignment_type,
                          is_primary=body.is_primary, start_date=body.start_date, source_ref=body.source_ref, created_by=ctx.uid)
    db.add(ep)
    if body.is_primary:
        emp.primary_position_id, emp.primary_org_unit_id = pos.id, pos.org_unit_id
    event = body.event_type
    if not event:
        if not body.is_primary:
            event = "assignment"
        elif old_unit and old_unit != pos.org_unit_id:
            event = "transfer"
        elif old_pos and pos.admin_level < old_pos.admin_level:
            event = "promotion"
        else:
            event = "position_change"
    titles = {"transfer": "نقل إلى وحدة أخرى", "promotion": "ترقية", "position_change": "تغيير المنصب", "assignment": "تكليف / إسناد منصب"}
    units = unit_names(db, [old_unit, pos.org_unit_id])
    details = {"from": {"position_id": old_pos.id if old_pos else None, "position_title": old_pos.title_ar if old_pos else None,
                        "unit_id": old_unit, "unit_name": units.get(old_unit)},
               "to": {"position_id": pos.id, "position_title": pos.title_ar, "unit_id": pos.org_unit_id, "unit_name": units.get(pos.org_unit_id)},
               "assignment_type": body.assignment_type, "source_ref": body.source_ref, "reason": body.reason}
    db.add(EmployeeHistory(employee_id=emp.id, event_type=event, title=titles[event], details=details,
                           effective_date=body.start_date, recorded_by=ctx.uid))
    db.flush()
    signals.emit(db, "employee.position_changed", {"employee_id": emp.id, "event": event, "position_id": pos.id, "unit_id": pos.org_unit_id})
    ctx.audit(f"employee.{event}", "employee", emp.id, old={**details["from"], "ended_assignments": ended}, new=details["to"], reason=body.reason)
    ctx.commit()
    return {"assignment": assignments_out(db, [ep])[0], "event_type": event, "employee": profile(ctx, emp)}


class EndAssignmentIn(BaseModel):
    end_date: date
    reason: str = Field(min_length=3, max_length=2000)


@router.post("/{eid}/positions/{aid}/end")
def end_assignment(eid: str, aid: str, body: EndAssignmentIn, ctx: Ctx = Depends(get_ctx)):
    emp = load_employee(ctx, eid, "employees.edit")
    ep = ctx.db.get(EmployeePosition, aid)
    if not ep or ep.employee_id != emp.id:
        raise NotFound()
    if ep.is_primary:
        raise Validation("لا يمكن إنهاء التعيين الأساسي مباشرة؛ استخدم إسناد منصب جديد")
    if ep.end_date and ep.end_date <= body.end_date:
        raise Conflict("التعيين منتهٍ بالفعل")
    if body.end_date < ep.start_date:
        raise Validation("تاريخ الانتهاء يسبق تاريخ البدء")
    old = iso(ep.end_date)
    ep.end_date = body.end_date
    ctx.db.add(EmployeeHistory(employee_id=emp.id, event_type="assignment", title="إنهاء تكليف",
                               details={"assignment_id": ep.id, "reason": body.reason}, effective_date=body.end_date, recorded_by=ctx.uid))
    ctx.audit("employee.assignment_end", "employee_position", ep.id, old={"end_date": old}, new={"end_date": iso(ep.end_date)}, reason=body.reason)
    ctx.commit()
    return assignments_out(ctx.db, [ep])[0]


@router.get("/{eid}/positions")
def list_assignments(eid: str, ctx: Ctx = Depends(get_ctx)):
    emp = load_employee(ctx, eid)
    return assignments_out(ctx.db, ctx.db.execute(select(EmployeePosition).where(EmployeePosition.employee_id == emp.id)
                                                  .order_by(EmployeePosition.start_date.desc())).scalars().all())


@router.get("/{eid}/history")
def employee_history(eid: str, ctx: Ctx = Depends(get_ctx)):
    emp = load_employee(ctx, eid)
    items = ctx.db.execute(select(EmployeeHistory).where(EmployeeHistory.employee_id == emp.id)
                           .order_by(EmployeeHistory.created_at.desc())).scalars().all()
    names = user_names(ctx.db, [h.recorded_by for h in items])
    return [{**row(h), "recorded_by_name": names.get(h.recorded_by)} for h in items]


# --------------------------------------------------------------------- photo --
@router.post("/{eid}/photo")
async def upload_photo(eid: str, file: UploadFile = File(...), ctx: Ctx = Depends(get_ctx)):
    emp = load_employee(ctx, eid, "employees.edit")
    name = file.filename or ""
    if name.rsplit(".", 1)[-1].lower() not in PHOTO_EXT:
        raise Validation("الصورة الشخصية يجب أن تكون PNG أو JPG أو WEBP")
    sf = fstore.intake(ctx.db, name, await file.read(), ctx.uid)
    if sf.mime not in ("image/png", "image/jpeg", "image/webp"):
        raise Validation("الصورة الشخصية يجب أن تكون PNG أو JPG أو WEBP")
    old = emp.photo_file_id
    emp.photo_file_id = sf.id
    ctx.audit("employee.photo", "employee", emp.id, old={"file": old}, new={"file": sf.id})
    ctx.commit()
    return {"ok": True, "has_photo": True}


@router.get("/{eid}/photo")
def get_photo(eid: str, ctx: Ctx = Depends(get_ctx)):
    emp = ctx.db.get(Employee, eid)
    if not emp or not (ctx.can_any_scope("org.view") or can_view_employee(ctx, emp)):
        raise NotFound()
    sf = ctx.db.get(StoredFile, emp.photo_file_id) if emp.photo_file_id else None
    if not sf:
        raise NotFound("لا توجد صورة لهذا الموظف")
    return Response(fstore.read(sf), media_type=sf.mime,
                    headers={"Cache-Control": "private, max-age=300", "X-Content-Type-Options": "nosniff"})


# ---------------------------------------------------------------- documents ---
class EmpDocIn(BaseModel):
    document_id: str
    kind: str = "other"
    notes: str | None = Field(default=None, max_length=2000)


@router.get("/{eid}/documents")
def list_employee_documents(eid: str, ctx: Ctx = Depends(get_ctx)):
    """Only documents the caller may see are returned (archive access policy applies)."""
    db = ctx.db
    emp = load_employee(ctx, eid)
    links = db.execute(select(EmployeeDocument, Document).join(Document, Document.id == EmployeeDocument.document_id)
                       .where(EmployeeDocument.employee_id == emp.id).order_by(EmployeeDocument.created_at.desc())).all()
    levels = level_map(db)
    visible = [(link, doc) for link, doc in links if doc_access.evaluate(ctx, doc, "view_metadata", levels).allowed]
    names = user_names(db, [link.created_by for link, _ in visible])
    return [{"id": link.id, "kind": link.kind, "notes": link.notes, "linked_at": iso(link.created_at),
             "linked_by": names.get(link.created_by),
             "document": {"id": doc.id, "doc_code": doc.doc_code, "title": doc.title, "status": doc.status,
                          "doc_date": iso(doc.doc_date), "confidentiality": level_brief(levels.get(doc.confidentiality_level_id))}}
            for link, doc in visible]


@router.post("/{eid}/documents")
def link_employee_document(eid: str, body: EmpDocIn, ctx: Ctx = Depends(get_ctx)):
    db = ctx.db
    emp = load_employee(ctx, eid, "employees.manage_documents")
    if body.kind not in DOC_KINDS:
        raise Validation("نوع المستند غير صالح", {"allowed": DOC_KINDS})
    doc = db.get(Document, body.document_id)
    if not doc or not doc_access.evaluate(ctx, doc, "view_metadata").allowed:
        raise NotFound("المستند غير موجود أو لا تملك صلاحية الوصول إليه")
    if db.execute(select(EmployeeDocument.id).where(EmployeeDocument.employee_id == emp.id, EmployeeDocument.document_id == doc.id)).first():
        raise Conflict("المستند مرتبط بملف الموظف بالفعل")
    link = EmployeeDocument(employee_id=emp.id, document_id=doc.id, kind=body.kind, notes=body.notes, created_by=ctx.uid)
    db.add(link)
    db.flush()
    signals.activity(db, "document", doc.id, "linked_employee", f"ربط المستند بملف موظف ({body.kind})", ctx.uid)
    ctx.audit("employee.document_link", "employee", emp.id, new={"document": doc.id, "kind": body.kind})
    ctx.commit()
    return {"id": link.id, "document_id": doc.id, "kind": link.kind}


@router.delete("/{eid}/documents/{link_id}")
def unlink_employee_document(eid: str, link_id: str, ctx: Ctx = Depends(get_ctx)):
    emp = load_employee(ctx, eid, "employees.manage_documents")
    link = ctx.db.get(EmployeeDocument, link_id)
    if not link or link.employee_id != emp.id:
        raise NotFound()
    old = {"document": link.document_id, "kind": link.kind}
    ctx.db.delete(link)
    ctx.audit("employee.document_unlink", "employee", emp.id, old=old)
    ctx.commit()
    return {"ok": True}
