"""Organisation: units tree, positions, typed relations, department relations, responsibilities,
interactive org chart, structure history, the authority matrix and the person card.

Structural changes are always saved as drafts (org.manage) and become official only through
org.approve with an approval reference. Authorities are entered as drafts (authority.manage) and
activated by a different person (authority.approve) who is not the holder (maker / checker).
"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import and_, func, or_, select

from ..core import signals
from ..core.context import Ctx, get_ctx, require_recent_mfa
from ..core.errors import Conflict, Forbidden, NotFound, Validation
from ..models import (Authority, DepartmentRelation, Employee, EmployeePosition, Letter, OrgRelation, OrgUnit, Position,
                      Request, Responsibility, Task, User, utcnow)
from ..models.org import HIERARCHICAL_RELATIONS, ORG_UNIT_TYPES, RELATION_TYPES
from ..services.authority import _active as authority_active
from ..services.authority import _code_matches, _covers
from .common import Page, iso, like, row, unit_names, user_names

router = APIRouter(prefix="/org", tags=["org"])
authority_router = APIRouter(prefix="/authorities", tags=["authority"])
routers = [authority_router]

AUTHORITY_TYPES = ("approval", "execution", "directive", "supervision", "review", "signature")
AUTHORITY_SOURCES = ("bylaw", "decision", "delegation", "regulation")
DEPT_RELATION_TYPES = ("coordination", "shared_responsibility", "service_provider", "oversight")
RELATION_SOURCES = ("bylaw", "decision", "delegation", "structure", "other")
CODE_RE = r"^[A-Za-z0-9_\-]+$"


# ------------------------------------------------------------------ helpers ---
def get_or_404(ctx: Ctx, model, oid: str | None):
    obj = ctx.db.get(model, oid) if oid else None
    if obj is None:
        raise NotFound()
    return obj


def can_in_scope(ctx: Ctx, perm: str, unit_id: str | None) -> bool:
    """Unit-scoped check; objects that are not tied to a unit need the permission globally."""
    return ctx.can(perm, unit_id) if unit_id else ctx.units_for(perm) is None


def require_in_scope(ctx: Ctx, perm: str, unit_id: str | None, target_type: str | None = None, target_id: str | None = None):
    if not can_in_scope(ctx, perm, unit_id):
        ctx.deny(f"perm:{perm}", target_type, target_id)
        raise Forbidden(details={"permission": perm})


def emp_briefs(db, ids) -> dict[str, dict]:
    ids = {i for i in ids if i}
    if not ids:
        return {}
    emps = db.execute(select(Employee).where(Employee.id.in_(ids))).scalars().all()
    pos_ids = {e.primary_position_id for e in emps if e.primary_position_id}
    pos = {p.id: p for p in db.execute(select(Position).where(Position.id.in_(pos_ids))).scalars()} if pos_ids else {}
    units = unit_names(db, [e.primary_org_unit_id for e in emps])
    out = {}
    for e in emps:
        p = pos.get(e.primary_position_id)
        out[e.id] = {"id": e.id, "name": e.full_name_ar, "name_en": e.full_name_en, "employee_no": e.employee_no,
                     "has_photo": bool(e.photo_file_id), "position_id": e.primary_position_id,
                     "position_title": p.title_ar if p else None, "admin_level": p.admin_level if p else None,
                     "is_manager": bool(p and p.is_manager), "unit_id": e.primary_org_unit_id,
                     "unit_name": units.get(e.primary_org_unit_id), "status": e.employment_status, "is_demo": e.is_demo}
    return out


def emp_names(db, ids) -> dict[str, str]:
    ids = {i for i in ids if i}
    if not ids:
        return {}
    return dict(db.execute(select(Employee.id, Employee.full_name_ar).where(Employee.id.in_(ids))).all())


def _active_on(start_col, end_col, at: date):
    return and_(or_(start_col.is_(None), start_col <= at), or_(end_col.is_(None), end_col >= at))


def occupants(db, position_ids, at: date | None = None) -> dict[str, list[str]]:
    """position id -> employee ids holding it on `at`."""
    position_ids = {p for p in position_ids if p}
    if not position_ids:
        return {}
    at = at or date.today()
    out: dict[str, list[str]] = {}
    for pid, eid in db.execute(select(EmployeePosition.position_id, EmployeePosition.employee_id).where(
            EmployeePosition.position_id.in_(position_ids), EmployeePosition.start_date <= at,
            or_(EmployeePosition.end_date.is_(None), EmployeePosition.end_date >= at))):
        out.setdefault(pid, []).append(eid)
    return out


def current_position_ids(db, employee_id: str, at: date | None = None) -> set[str]:
    at = at or date.today()
    return set(db.execute(select(EmployeePosition.position_id).where(
        EmployeePosition.employee_id == employee_id, EmployeePosition.start_date <= at,
        or_(EmployeePosition.end_date.is_(None), EmployeePosition.end_date >= at))).scalars())


class ReasonIn(BaseModel):
    reason: str = Field(min_length=3, max_length=2000)


# -------------------------------------------------------------------- units ---
UNIT_FIELDS = ("id", "parent_id", "code", "name_ar", "name_en", "unit_type", "status", "is_demo", "sort_order",
               "manager_employee_id", "approval_ref", "approved_at", "valid_from", "valid_to", "source_note")


def unit_out(u: OrgUnit, mgr_names: dict | None = None) -> dict:
    d = row(u, UNIT_FIELDS)
    d["manager_name"] = (mgr_names or {}).get(u.manager_employee_id)
    return d


class UnitIn(BaseModel):
    name_ar: str = Field(min_length=2, max_length=190)
    name_en: str | None = Field(default=None, max_length=190)
    code: str | None = Field(default=None, max_length=40, pattern=CODE_RE)
    parent_id: str | None = None
    unit_type: str = "department"
    description: str | None = None
    responsibilities: str | None = None
    manager_employee_id: str | None = None
    source_note: str | None = None
    valid_from: date | None = None
    sort_order: int = 0


class UnitUpdate(BaseModel):
    name_ar: str | None = Field(default=None, min_length=2, max_length=190)
    name_en: str | None = Field(default=None, max_length=190)
    code: str | None = Field(default=None, max_length=40, pattern=CODE_RE)
    parent_id: str | None = None
    unit_type: str | None = None
    description: str | None = None
    responsibilities: str | None = None
    manager_employee_id: str | None = None
    source_note: str | None = None
    valid_from: date | None = None
    sort_order: int | None = None
    status: str | None = Field(default=None, pattern="^(draft|pending_approval|approved)$")
    approval_ref: str | None = Field(default=None, max_length=190)


def _validate_unit(ctx: Ctx, data: dict, unit: OrgUnit | None = None) -> None:
    db = ctx.db
    if "unit_type" in data and data["unit_type"] not in ORG_UNIT_TYPES:
        raise Validation("نوع الوحدة غير صالح", {"allowed": ORG_UNIT_TYPES})
    if "name_ar" in data and not data["name_ar"]:
        raise Validation("اسم الوحدة مطلوب")
    if data.get("parent_id"):
        parent = db.get(OrgUnit, data["parent_id"])
        if not parent or parent.status == "archived":
            raise Validation("الوحدة الأم غير موجودة أو مؤرشفة")
        if unit is not None and data["parent_id"] in ctx.org.subtree(unit.id):
            raise Conflict("لا يمكن نقل الوحدة تحت إحدى وحداتها الفرعية (تبعية دائرية)", "unit_cycle")
    if data.get("manager_employee_id") and not db.get(Employee, data["manager_employee_id"]):
        raise Validation("مدير الوحدة غير موجود في سجل الموظفين")
    if data.get("code"):
        q = select(OrgUnit.id).where(OrgUnit.code == data["code"])
        if unit is not None:
            q = q.where(OrgUnit.id != unit.id)
        if db.execute(q).first():
            raise Conflict("رمز الوحدة مستخدم")


def _approve_unit(ctx: Ctx, u: OrgUnit, ref: str | None) -> None:
    ctx.require("org.approve", u.id, "org_unit", u.id)
    if not (ref or "").strip():
        raise Validation("مرجع الاعتماد (رقم القرار / المحضر) مطلوب")
    if u.status == "approved":
        raise Conflict("الوحدة معتمدة بالفعل")
    if u.status == "archived":
        raise Conflict("لا يمكن اعتماد وحدة مؤرشفة")
    u.status, u.approved_by, u.approved_at, u.approval_ref = "approved", ctx.uid, utcnow(), ref.strip()
    if not u.valid_from:
        u.valid_from = date.today()


@router.get("/units")
def list_units(ctx: Ctx = Depends(get_ctx), status: str | None = None, include_archived: bool = False,
               q: str | None = None, unit_type: str | None = None):
    ctx.require("org.view")
    stmt = select(OrgUnit).order_by(OrgUnit.sort_order, OrgUnit.name_ar)
    if status:
        stmt = stmt.where(OrgUnit.status == status)
    elif not include_archived:
        stmt = stmt.where(OrgUnit.status != "archived")
    if unit_type:
        stmt = stmt.where(OrgUnit.unit_type == unit_type)
    if q:
        stmt = stmt.where(or_(OrgUnit.name_ar.ilike(like(q)), OrgUnit.name_en.ilike(like(q)), OrgUnit.code.ilike(like(q))))
    units = ctx.db.execute(stmt).scalars().all()
    mgrs = emp_names(ctx.db, [u.manager_employee_id for u in units])
    return [unit_out(u, mgrs) for u in units]


@router.get("/tree")
def org_tree(ctx: Ctx = Depends(get_ctx), include_archived: bool = False):
    ctx.require("org.view")
    db = ctx.db
    stmt = select(OrgUnit).order_by(OrgUnit.sort_order, OrgUnit.name_ar)
    if not include_archived:
        stmt = stmt.where(OrgUnit.status != "archived")
    units = db.execute(stmt).scalars().all()
    emp_c = dict(db.execute(select(Employee.primary_org_unit_id, func.count()).where(
        Employee.employment_status == "active").group_by(Employee.primary_org_unit_id)).all())
    pos_c = dict(db.execute(select(Position.org_unit_id, func.count()).where(
        Position.status != "archived").group_by(Position.org_unit_id)).all())
    mgrs = emp_names(db, [u.manager_employee_id for u in units])
    nodes = {u.id: {**unit_out(u, mgrs), "employee_count": emp_c.get(u.id, 0), "position_count": pos_c.get(u.id, 0),
                    "children": []} for u in units}
    roots = []
    for u in units:
        (nodes[u.parent_id]["children"] if u.parent_id in nodes else roots).append(nodes[u.id])

    def total(n: dict) -> int:
        n["child_count"] = len(n["children"])
        n["employee_total"] = n["employee_count"] + sum(total(c) for c in n["children"])
        return n["employee_total"]

    for r in roots:
        total(r)
    return roots


def _owner_labels(db, items: list[Responsibility]) -> dict[str, str]:
    units = unit_names(db, [r.owner_id for r in items if r.owner_type == "org_unit"])
    pos_ids = [r.owner_id for r in items if r.owner_type == "position"]
    pos = dict(db.execute(select(Position.id, Position.title_ar).where(Position.id.in_(pos_ids))).all()) if pos_ids else {}
    emps = emp_names(db, [r.owner_id for r in items if r.owner_type == "employee"])
    return {**units, **pos, **emps}


def resp_out(db, items: list[Responsibility]) -> list[dict]:
    owners = _owner_labels(db, items)
    shared = unit_names(db, [r.shared_with_unit_id for r in items])
    return [{**row(r), "owner_name": owners.get(r.owner_id), "shared_with_unit_name": shared.get(r.shared_with_unit_id)}
            for r in items]


def dept_rel_out(db, items: list[DepartmentRelation], perspective: str | None = None) -> list[dict]:
    units = unit_names(db, [r.unit_a_id for r in items] + [r.unit_b_id for r in items])
    coords = emp_names(db, [r.coordinator_employee_id for r in items])
    out = []
    for r in items:
        d = {**row(r), "unit_a_name": units.get(r.unit_a_id), "unit_b_name": units.get(r.unit_b_id),
             "coordinator_name": coords.get(r.coordinator_employee_id)}
        if perspective:
            other = r.unit_b_id if r.unit_a_id == perspective else r.unit_a_id
            d["other_unit"] = {"id": other, "name": units.get(other)}
        out.append(d)
    return out


@router.get("/units/{unit_id}")
def unit_page(unit_id: str, ctx: Ctx = Depends(get_ctx)):
    ctx.require("org.view")
    db = ctx.db
    u = get_or_404(ctx, OrgUnit, unit_id)
    children = db.execute(select(OrgUnit).where(OrgUnit.parent_id == u.id).order_by(OrgUnit.sort_order, OrgUnit.name_ar)).scalars().all()
    positions = db.execute(select(Position).where(Position.org_unit_id == u.id).order_by(Position.admin_level, Position.title_ar)).scalars().all()
    emp_ids = list(db.execute(select(Employee.id).where(Employee.primary_org_unit_id == u.id).order_by(Employee.full_name_ar)).scalars())
    occ = occupants(db, [p.id for p in positions])
    briefs = emp_briefs(db, emp_ids + [u.manager_employee_id] + [e for v in occ.values() for e in v])
    drels = db.execute(select(DepartmentRelation).where(
        or_(DepartmentRelation.unit_a_id == u.id, DepartmentRelation.unit_b_id == u.id),
        DepartmentRelation.status == "active")).scalars().all()
    resps = db.execute(select(Responsibility).where(Responsibility.status == "active", or_(
        and_(Responsibility.owner_type == "org_unit", Responsibility.owner_id == u.id),
        Responsibility.shared_with_unit_id == u.id))).scalars().all()
    own = [r for r in resps if r.owner_type == "org_unit" and r.owner_id == u.id and not r.shared_with_unit_id]
    shared = [r for r in resps if r not in own]
    anc = ctx.org.ancestors(u.id)
    names = unit_names(db, anc)
    mgrs = emp_names(db, [c.manager_employee_id for c in children])
    child_emp = dict(db.execute(select(Employee.primary_org_unit_id, func.count()).where(
        Employee.primary_org_unit_id.in_([c.id for c in children]), Employee.employment_status == "active")
        .group_by(Employee.primary_org_unit_id)).all()) if children else {}

    def count(col, extra=None):
        stmt = select(func.count()).where(col == u.id)
        if extra is not None:
            stmt = stmt.where(extra)
        return db.execute(stmt).scalar() or 0

    counts = {
        "employees": len(emp_ids), "positions": len(positions), "children": len(children),
        "requests": count(Request.department_id), "open_requests": count(Request.department_id, Request.status.notin_(("closed", "cancelled", "rejected", "draft"))),
        "letters": count(Letter.department_id), "tasks": count(Task.department_id),
        "open_tasks": count(Task.department_id, Task.status.notin_(("completed", "cancelled"))),
    }
    return {
        **unit_out(u, {u.manager_employee_id: briefs.get(u.manager_employee_id, {}).get("name")}),
        "description": u.description, "responsibilities": u.responsibilities,
        "created_at": iso(u.created_at), "updated_at": iso(u.updated_at),
        "breadcrumb": [{"id": a, "name": names.get(a)} for a in reversed(anc)],
        "manager": briefs.get(u.manager_employee_id),
        "employees": [briefs[e] for e in emp_ids if e in briefs],
        "children": [{**unit_out(c, mgrs), "employee_count": child_emp.get(c.id, 0)} for c in children],
        "positions": [{**row(p), "occupants": [briefs[e] for e in occ.get(p.id, []) if e in briefs]} for p in positions],
        "department_relations": dept_rel_out(db, drels, u.id),
        "responsibility_items": resp_out(db, own),
        "shared_responsibilities": resp_out(db, shared),
        "counts": counts,
        "can_manage": ctx.can("org.manage", u.id), "can_approve": ctx.can("org.approve", u.id),
    }


@router.post("/units")
def create_unit(body: UnitIn, ctx: Ctx = Depends(get_ctx)):
    require_in_scope(ctx, "org.manage", body.parent_id, "org_unit", None)
    data = body.model_dump()
    _validate_unit(ctx, data)
    u = OrgUnit(**data, status="draft", created_by=ctx.uid)
    ctx.db.add(u)
    ctx.db.flush()
    signals.activity(ctx.db, "org_unit", u.id, "created", f"إنشاء وحدة تنظيمية (مسودة): {u.name_ar}", ctx.uid)
    ctx.audit("org.unit.create", "org_unit", u.id, new={k: iso(v) for k, v in data.items()})
    ctx.commit()
    return unit_out(u)


@router.put("/units/{unit_id}")
def update_unit(unit_id: str, body: UnitUpdate, ctx: Ctx = Depends(get_ctx)):
    u = get_or_404(ctx, OrgUnit, unit_id)
    if u.status == "archived":
        raise Conflict("لا يمكن تعديل وحدة مؤرشفة")
    data = body.model_dump(exclude_unset=True)
    status, ref = data.pop("status", None), data.pop("approval_ref", None)
    changes = {k: v for k, v in data.items() if getattr(u, k) != v}
    if not changes and status is None:
        raise Validation("لا توجد تغييرات")
    old_status = u.status
    old = {k: iso(getattr(u, k)) for k in changes}
    # every permission check runs before anything is modified
    if changes or (status and status != "approved"):
        ctx.require("org.manage", u.id, "org_unit", u.id)
    if "parent_id" in changes:
        require_in_scope(ctx, "org.manage", changes["parent_id"], "org_unit", u.id)
    if status == "approved":
        ctx.require("org.approve", u.id, "org_unit", u.id)
    if changes:
        _validate_unit(ctx, changes, u)
        for k, v in changes.items():
            setattr(u, k, v)
        # any change to the structure makes it a draft again until re-approved
        u.status, u.approved_by, u.approved_at, u.approval_ref = "draft", None, None, None
    if status == "approved":
        _approve_unit(ctx, u, ref)
    elif status:
        u.status = status
    new = {**{k: iso(v) for k, v in changes.items()}, "status": u.status}
    signals.activity(ctx.db, "org_unit", u.id, "updated", f"تعديل الوحدة التنظيمية: {u.name_ar}", ctx.uid,
                     old={**old, "status": old_status}, new=new)
    ctx.audit("org.unit.update", "org_unit", u.id, old={**old, "status": old_status}, new=new)
    ctx.commit()
    return unit_out(u)


@router.post("/units/{unit_id}/submit")
def submit_unit(unit_id: str, ctx: Ctx = Depends(get_ctx)):
    u = get_or_404(ctx, OrgUnit, unit_id)
    ctx.require("org.manage", u.id, "org_unit", u.id)
    if u.status != "draft":
        raise Conflict("يمكن رفع المسودات فقط للاعتماد")
    u.status = "pending_approval"
    ctx.audit("org.unit.submit", "org_unit", u.id, old={"status": "draft"}, new={"status": u.status})
    ctx.commit()
    return unit_out(u)


class ApproveRefIn(BaseModel):
    approval_ref: str = Field(min_length=2, max_length=190)
    note: str | None = None


@router.post("/units/{unit_id}/approve")
def approve_unit(unit_id: str, body: ApproveRefIn, ctx: Ctx = Depends(get_ctx)):
    u = get_or_404(ctx, OrgUnit, unit_id)
    old = u.status
    _approve_unit(ctx, u, body.approval_ref)
    signals.activity(ctx.db, "org_unit", u.id, "approved", f"اعتماد الوحدة التنظيمية: {u.name_ar}", ctx.uid,
                     reason=f"{body.approval_ref} {body.note or ''}".strip())
    signals.emit(ctx.db, "org.unit.approved", {"unit_id": u.id, "name_ar": u.name_ar, "approval_ref": u.approval_ref})
    ctx.audit("org.unit.approve", "org_unit", u.id, old={"status": old},
              new={"status": u.status, "approval_ref": u.approval_ref}, reason=body.note)
    ctx.commit()
    return unit_out(u)


@router.post("/units/{unit_id}/archive")
def archive_unit(unit_id: str, body: ReasonIn, ctx: Ctx = Depends(get_ctx)):
    """Units are never deleted: they are archived with an end date so history stays intact."""
    db = ctx.db
    u = get_or_404(ctx, OrgUnit, unit_id)
    ctx.require("org.manage", u.id, "org_unit", u.id)
    if u.status == "archived":
        raise Conflict("الوحدة مؤرشفة بالفعل")
    if db.execute(select(OrgUnit.id).where(OrgUnit.parent_id == u.id, OrgUnit.status != "archived")).first():
        raise Conflict("لا يمكن أرشفة وحدة لها وحدات فرعية نشطة؛ انقل الوحدات الفرعية أو أرشفها أولًا")
    if db.execute(select(Employee.id).where(Employee.primary_org_unit_id == u.id, Employee.employment_status == "active")).first():
        raise Conflict("لا يمكن أرشفة وحدة بها موظفون نشطون؛ انقلهم إلى وحدة أخرى أولًا")
    old = u.status
    u.status, u.valid_to = "archived", date.today()
    signals.activity(db, "org_unit", u.id, "archived", f"أرشفة الوحدة التنظيمية: {u.name_ar}", ctx.uid, reason=body.reason)
    ctx.audit("org.unit.archive", "org_unit", u.id, old={"status": old}, new={"status": "archived", "valid_to": iso(u.valid_to)},
              reason=body.reason)
    ctx.commit()
    return unit_out(u)


# ---------------------------------------------------------------- positions ---
class PositionIn(BaseModel):
    org_unit_id: str
    title_ar: str = Field(min_length=2, max_length=190)
    title_en: str | None = Field(default=None, max_length=190)
    code: str | None = Field(default=None, max_length=40, pattern=CODE_RE)
    admin_level: int = Field(default=5, ge=1, le=20)
    is_manager: bool = False
    responsibilities: str | None = None


class PositionUpdate(BaseModel):
    org_unit_id: str | None = None
    title_ar: str | None = Field(default=None, min_length=2, max_length=190)
    title_en: str | None = Field(default=None, max_length=190)
    code: str | None = Field(default=None, max_length=40, pattern=CODE_RE)
    admin_level: int | None = Field(default=None, ge=1, le=20)
    is_manager: bool | None = None
    responsibilities: str | None = None


def _check_position(ctx: Ctx, data: dict, pos: Position | None = None) -> None:
    if "org_unit_id" in data:
        unit = ctx.db.get(OrgUnit, data["org_unit_id"])
        if not unit or unit.status == "archived":
            raise Validation("الوحدة التنظيمية غير موجودة أو مؤرشفة")
    if data.get("code"):
        q = select(Position.id).where(Position.code == data["code"])
        if pos is not None:
            q = q.where(Position.id != pos.id)
        if ctx.db.execute(q).first():
            raise Conflict("رمز المنصب مستخدم")


def position_out(db, items: list[Position]) -> list[dict]:
    occ = occupants(db, [p.id for p in items])
    names = emp_names(db, [e for v in occ.values() for e in v])
    units = unit_names(db, [p.org_unit_id for p in items])
    return [{**row(p), "unit_name": units.get(p.org_unit_id),
             "occupants": [{"id": e, "name": names.get(e)} for e in occ.get(p.id, [])]} for p in items]


@router.get("/positions")
def list_positions(ctx: Ctx = Depends(get_ctx), unit_id: str | None = None, status: str | None = None,
                   q: str | None = None, include_subunits: bool = False):
    ctx.require("org.view")
    stmt = select(Position).order_by(Position.admin_level, Position.title_ar)
    if unit_id:
        stmt = stmt.where(Position.org_unit_id.in_(ctx.org.subtree(unit_id) if include_subunits else {unit_id}))
    if status:
        stmt = stmt.where(Position.status == status)
    else:
        stmt = stmt.where(Position.status != "archived")
    if q:
        stmt = stmt.where(or_(Position.title_ar.ilike(like(q)), Position.title_en.ilike(like(q)), Position.code.ilike(like(q))))
    return position_out(ctx.db, ctx.db.execute(stmt).scalars().all())


@router.get("/positions/{pid}")
def get_position(pid: str, ctx: Ctx = Depends(get_ctx)):
    ctx.require("org.view")
    p = get_or_404(ctx, Position, pid)
    resps = ctx.db.execute(select(Responsibility).where(Responsibility.owner_type == "position", Responsibility.owner_id == p.id,
                                                       Responsibility.status == "active")).scalars().all()
    return {**position_out(ctx.db, [p])[0], "responsibility_items": resp_out(ctx.db, resps)}


@router.post("/positions")
def create_position(body: PositionIn, ctx: Ctx = Depends(get_ctx)):
    ctx.require("org.manage", body.org_unit_id, "position", None)
    data = body.model_dump()
    _check_position(ctx, data)
    p = Position(**data, status="draft")
    ctx.db.add(p)
    ctx.db.flush()
    ctx.audit("org.position.create", "position", p.id, new=data)
    ctx.commit()
    return position_out(ctx.db, [p])[0]


@router.put("/positions/{pid}")
def update_position(pid: str, body: PositionUpdate, ctx: Ctx = Depends(get_ctx)):
    p = get_or_404(ctx, Position, pid)
    ctx.require("org.manage", p.org_unit_id, "position", p.id)
    if p.status == "archived":
        raise Conflict("لا يمكن تعديل منصب مؤرشف")
    changes = {k: v for k, v in body.model_dump(exclude_unset=True).items() if getattr(p, k) != v}
    if not changes:
        raise Validation("لا توجد تغييرات")
    if "org_unit_id" in changes:
        ctx.require("org.manage", changes["org_unit_id"], "position", p.id)
        if occupants(ctx.db, [p.id]).get(p.id):
            raise Conflict("لا يمكن نقل منصب مشغول إلى وحدة أخرى؛ استخدم نقل الموظف بدلًا من ذلك")
    _check_position(ctx, changes, p)
    old = {k: getattr(p, k) for k in changes}
    old_status = p.status
    for k, v in changes.items():
        setattr(p, k, v)
    p.status, p.approved_by, p.approved_at = "draft", None, None
    ctx.audit("org.position.update", "position", p.id, old={**old, "status": old_status}, new={**changes, "status": "draft"})
    ctx.commit()
    return position_out(ctx.db, [p])[0]


class OptionalNoteIn(BaseModel):
    note: str | None = Field(default=None, max_length=2000)


@router.post("/positions/{pid}/approve")
def approve_position(pid: str, body: OptionalNoteIn, ctx: Ctx = Depends(get_ctx)):
    p = get_or_404(ctx, Position, pid)
    ctx.require("org.approve", p.org_unit_id, "position", p.id)
    if p.status not in ("draft", "pending_approval"):
        raise Conflict("المنصب ليس في حالة تسمح بالاعتماد")
    old = p.status
    p.status, p.approved_by, p.approved_at = "approved", ctx.uid, utcnow()
    ctx.audit("org.position.approve", "position", p.id, old={"status": old}, new={"status": "approved"}, reason=body.note)
    ctx.commit()
    return position_out(ctx.db, [p])[0]


@router.post("/positions/{pid}/archive")
def archive_position(pid: str, body: ReasonIn, ctx: Ctx = Depends(get_ctx)):
    p = get_or_404(ctx, Position, pid)
    ctx.require("org.manage", p.org_unit_id, "position", p.id)
    if p.status == "archived":
        raise Conflict("المنصب مؤرشف بالفعل")
    if occupants(ctx.db, [p.id]).get(p.id):
        raise Conflict("لا يمكن أرشفة منصب مشغول حاليًا")
    old = p.status
    p.status = "archived"
    ctx.audit("org.position.archive", "position", p.id, old={"status": old}, new={"status": "archived"}, reason=body.reason)
    ctx.commit()
    return position_out(ctx.db, [p])[0]


# ---------------------------------------------------------------- relations ---
class RelationIn(BaseModel):
    relation_type: str
    party_a_id: str
    party_b_id: str
    scope_note: str | None = None
    source_type: str | None = None
    source_ref: str | None = Field(default=None, max_length=190)
    start_date: date | None = None
    end_date: date | None = None
    replace_existing: bool = False  # administrative_reporting: end the current direct-manager line first


def relation_cycle(db, rtype: str, a: str, b: str) -> bool:
    """True when B already (transitively) reports to A for this relation type, so A -> B would close a loop."""
    edges: dict[str, list[str]] = {}
    for x, y in db.execute(select(OrgRelation.party_a_id, OrgRelation.party_b_id).where(
            OrgRelation.relation_type == rtype, OrgRelation.status.in_(("active", "pending_approval")))):
        edges.setdefault(x, []).append(y)
    seen, stack = set(), [b]
    while stack:
        cur = stack.pop()
        if cur == a:
            return True
        if cur in seen:
            continue
        seen.add(cur)
        stack.extend(edges.get(cur, []))
    return False


def relation_out(db, items: list[OrgRelation]) -> list[dict]:
    names = emp_names(db, [r.party_a_id for r in items] + [r.party_b_id for r in items])
    users = user_names(db, [r.created_by for r in items])
    return [{**row(r), "party_a_name": names.get(r.party_a_id), "party_b_name": names.get(r.party_b_id),
             "created_by_name": users.get(r.created_by)} for r in items]


@router.get("/relations")
def list_relations(ctx: Ctx = Depends(get_ctx), employee_id: str | None = None, relation_type: str | None = None,
                   status: str | None = "active"):
    ctx.require("org.view")
    stmt = select(OrgRelation).order_by(OrgRelation.created_at.desc())
    if employee_id:
        stmt = stmt.where(or_(OrgRelation.party_a_id == employee_id, OrgRelation.party_b_id == employee_id))
    if relation_type:
        stmt = stmt.where(OrgRelation.relation_type == relation_type)
    if status and status != "all":
        stmt = stmt.where(OrgRelation.status == status)
    return relation_out(ctx.db, ctx.db.execute(stmt.limit(1000)).scalars().all())


@router.post("/relations")
def create_relation(body: RelationIn, ctx: Ctx = Depends(get_ctx)):
    db = ctx.db
    if body.relation_type not in RELATION_TYPES:
        raise Validation("نوع العلاقة غير صالح", {"allowed": RELATION_TYPES})
    if body.source_type and body.source_type not in RELATION_SOURCES:
        raise Validation("مصدر العلاقة غير صالح", {"allowed": RELATION_SOURCES})
    if body.party_a_id == body.party_b_id:
        raise Validation("لا يمكن إنشاء علاقة بين الموظف ونفسه", code="self_relation")
    a, b = db.get(Employee, body.party_a_id), db.get(Employee, body.party_b_id)
    if not a or not b:
        raise NotFound("الموظف غير موجود")
    require_in_scope(ctx, "relations.manage", a.primary_org_unit_id, "employee", a.id)
    if body.start_date and body.end_date and body.end_date < body.start_date:
        raise Validation("تاريخ الانتهاء يسبق تاريخ البدء")
    dup = select(OrgRelation.id).where(OrgRelation.relation_type == body.relation_type, OrgRelation.status == "active")
    pair = and_(OrgRelation.party_a_id == a.id, OrgRelation.party_b_id == b.id)
    if body.relation_type == "coordination":
        pair = or_(pair, and_(OrgRelation.party_a_id == b.id, OrgRelation.party_b_id == a.id))
    if db.execute(dup.where(pair)).first():
        raise Conflict("هذه العلاقة مسجلة بالفعل")
    if body.relation_type in HIERARCHICAL_RELATIONS and relation_cycle(db, body.relation_type, a.id, b.id):
        raise Conflict("لا يمكن إنشاء هذه العلاقة لأنها تُحدث تبعية دائرية في التسلسل الإداري", "relation_cycle")
    replaced = []
    if body.relation_type == "administrative_reporting":
        current = db.execute(select(OrgRelation).where(OrgRelation.relation_type == "administrative_reporting",
                                                       OrgRelation.party_a_id == a.id, OrgRelation.status == "active")).scalars().all()
        if current and not body.replace_existing:
            raise Conflict("للموظف رئيس مباشر إداري نشط بالفعل؛ أنهِ العلاقة الحالية أو اختر الاستبدال", "manager_exists")
        for r in current:
            r.status, r.end_date = "ended", body.start_date or date.today()
            replaced.append(r.id)
    r = OrgRelation(relation_type=body.relation_type, party_a_id=a.id, party_b_id=b.id, scope_note=body.scope_note,
                    source_type=body.source_type, source_ref=body.source_ref, start_date=body.start_date or date.today(),
                    end_date=body.end_date, status="active", created_by=ctx.uid)
    db.add(r)
    db.flush()
    signals.activity(db, "employee", a.id, "relation_added", f"علاقة {body.relation_type}: {a.full_name_ar} ← {b.full_name_ar}", ctx.uid)
    ctx.audit("org.relation.create", "org_relation", r.id, old={"ended": replaced} if replaced else None,
              new={"type": r.relation_type, "a": a.id, "b": b.id, "source_ref": r.source_ref})
    ctx.commit()
    return relation_out(db, [r])[0]


class EndIn(BaseModel):
    reason: str = Field(min_length=3, max_length=2000)
    end_date: date | None = None


@router.post("/relations/{rid}/end")
def end_relation(rid: str, body: EndIn, ctx: Ctx = Depends(get_ctx)):
    r = get_or_404(ctx, OrgRelation, rid)
    a = ctx.db.get(Employee, r.party_a_id)
    require_in_scope(ctx, "relations.manage", a.primary_org_unit_id if a else None, "org_relation", r.id)
    if r.status == "ended":
        raise Conflict("العلاقة منتهية بالفعل")
    old = {"status": r.status, "end_date": iso(r.end_date)}
    r.status, r.end_date = "ended", body.end_date or date.today()
    ctx.audit("org.relation.end", "org_relation", r.id, old=old, new={"status": "ended", "end_date": iso(r.end_date)}, reason=body.reason)
    ctx.commit()
    return relation_out(ctx.db, [r])[0]


# ----------------------------------------------------- department relations ---
class DeptRelIn(BaseModel):
    unit_a_id: str
    unit_b_id: str
    relation_type: str
    description: str | None = None
    coordinator_employee_id: str | None = None
    communication_mode: str = Field(default="via_hierarchy", pattern="^(direct|via_hierarchy)$")


class DeptRelUpdate(BaseModel):
    description: str | None = None
    coordinator_employee_id: str | None = None
    communication_mode: str | None = Field(default=None, pattern="^(direct|via_hierarchy)$")
    status: str | None = Field(default=None, pattern="^(active|ended)$")


@router.get("/department-relations")
def list_dept_relations(ctx: Ctx = Depends(get_ctx), unit_id: str | None = None, relation_type: str | None = None,
                        status: str | None = "active"):
    ctx.require("org.view")
    stmt = select(DepartmentRelation).order_by(DepartmentRelation.created_at.desc())
    if unit_id:
        stmt = stmt.where(or_(DepartmentRelation.unit_a_id == unit_id, DepartmentRelation.unit_b_id == unit_id))
    if relation_type:
        stmt = stmt.where(DepartmentRelation.relation_type == relation_type)
    if status:
        stmt = stmt.where(DepartmentRelation.status == status)
    return dept_rel_out(ctx.db, ctx.db.execute(stmt).scalars().all(), unit_id)


@router.post("/department-relations")
def create_dept_relation(body: DeptRelIn, ctx: Ctx = Depends(get_ctx)):
    db = ctx.db
    ctx.require("org.manage", body.unit_a_id, "department_relation", None)
    if body.relation_type not in DEPT_RELATION_TYPES:
        raise Validation("نوع العلاقة غير صالح", {"allowed": DEPT_RELATION_TYPES})
    if body.unit_a_id == body.unit_b_id:
        raise Validation("اختر وحدتين مختلفتين")
    for uid in (body.unit_a_id, body.unit_b_id):
        unit = db.get(OrgUnit, uid)
        if not unit or unit.status == "archived":
            raise Validation("الوحدة غير موجودة أو مؤرشفة")
    if body.coordinator_employee_id and not db.get(Employee, body.coordinator_employee_id):
        raise Validation("منسق العلاقة غير موجود")
    pairs = [(body.unit_a_id, body.unit_b_id), (body.unit_b_id, body.unit_a_id)]
    existing = None
    for ua, ub in pairs:
        existing = existing or db.execute(select(DepartmentRelation).where(
            DepartmentRelation.unit_a_id == ua, DepartmentRelation.unit_b_id == ub,
            DepartmentRelation.relation_type == body.relation_type)).scalar_one_or_none()
    if existing and existing.status == "active":
        raise Conflict("العلاقة بين الوحدتين مسجلة بالفعل")
    if existing:  # re-activate the ended row (unique per pair + type) instead of duplicating it
        old = row(existing)
        for k, v in body.model_dump(exclude={"unit_a_id", "unit_b_id"}).items():
            setattr(existing, k, v)
        existing.status = "active"
        r = existing
    else:
        old = None
        r = DepartmentRelation(**body.model_dump(), status="active")
        db.add(r)
        db.flush()
    ctx.audit("org.department_relation.create", "department_relation", r.id, old=old, new=body.model_dump())
    ctx.commit()
    return dept_rel_out(db, [r])[0]


@router.put("/department-relations/{rid}")
def update_dept_relation(rid: str, body: DeptRelUpdate, ctx: Ctx = Depends(get_ctx)):
    r = get_or_404(ctx, DepartmentRelation, rid)
    ctx.require("org.manage", r.unit_a_id, "department_relation", r.id)
    changes = {k: v for k, v in body.model_dump(exclude_unset=True).items() if getattr(r, k) != v}
    if not changes:
        raise Validation("لا توجد تغييرات")
    if changes.get("coordinator_employee_id") and not ctx.db.get(Employee, changes["coordinator_employee_id"]):
        raise Validation("منسق العلاقة غير موجود")
    old = {k: getattr(r, k) for k in changes}
    for k, v in changes.items():
        setattr(r, k, v)
    ctx.audit("org.department_relation.update", "department_relation", r.id, old=old, new=changes)
    ctx.commit()
    return dept_rel_out(ctx.db, [r])[0]


@router.delete("/department-relations/{rid}")
def end_dept_relation(rid: str, ctx: Ctx = Depends(get_ctx)):
    """Ends the relation (kept for history)."""
    r = get_or_404(ctx, DepartmentRelation, rid)
    ctx.require("org.manage", r.unit_a_id, "department_relation", r.id)
    if r.status != "active":
        raise Conflict("العلاقة منتهية بالفعل")
    r.status = "ended"
    ctx.audit("org.department_relation.end", "department_relation", r.id, old={"status": "active"}, new={"status": "ended"})
    ctx.commit()
    return {"ok": True}


# ------------------------------------------------------------ responsibilities -
class RespIn(BaseModel):
    owner_type: str = Field(pattern="^(org_unit|position|employee)$")
    owner_id: str
    title: str = Field(min_length=2, max_length=300)
    description: str | None = None
    shared_with_unit_id: str | None = None
    source_ref: str | None = Field(default=None, max_length=190)


class RespUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=2, max_length=300)
    description: str | None = None
    shared_with_unit_id: str | None = None
    source_ref: str | None = Field(default=None, max_length=190)


def _owner_unit(db, owner_type: str, owner_id: str) -> str | None:
    model = {"org_unit": OrgUnit, "position": Position, "employee": Employee}[owner_type]
    obj = db.get(model, owner_id)
    if obj is None:
        raise Validation("الجهة المسؤولة غير موجودة")
    return {"org_unit": lambda o: o.id, "position": lambda o: o.org_unit_id, "employee": lambda o: o.primary_org_unit_id}[owner_type](obj)


@router.get("/responsibilities")
def list_responsibilities(ctx: Ctx = Depends(get_ctx), owner_type: str | None = None, owner_id: str | None = None,
                          unit_id: str | None = None, status: str | None = "active"):
    ctx.require("org.view")
    stmt = select(Responsibility).order_by(Responsibility.created_at)
    if owner_type:
        stmt = stmt.where(Responsibility.owner_type == owner_type)
    if owner_id:
        stmt = stmt.where(Responsibility.owner_id == owner_id)
    if unit_id:
        stmt = stmt.where(or_(and_(Responsibility.owner_type == "org_unit", Responsibility.owner_id == unit_id),
                              Responsibility.shared_with_unit_id == unit_id))
    if status:
        stmt = stmt.where(Responsibility.status == status)
    return resp_out(ctx.db, ctx.db.execute(stmt).scalars().all())


@router.post("/responsibilities")
def create_responsibility(body: RespIn, ctx: Ctx = Depends(get_ctx)):
    unit = _owner_unit(ctx.db, body.owner_type, body.owner_id)
    require_in_scope(ctx, "org.manage", unit, "responsibility", None)
    if body.shared_with_unit_id and not ctx.db.get(OrgUnit, body.shared_with_unit_id):
        raise Validation("الوحدة المشاركة غير موجودة")
    r = Responsibility(**body.model_dump(), status="active")
    ctx.db.add(r)
    ctx.db.flush()
    ctx.audit("org.responsibility.create", "responsibility", r.id, new=body.model_dump())
    ctx.commit()
    return resp_out(ctx.db, [r])[0]


@router.put("/responsibilities/{rid}")
def update_responsibility(rid: str, body: RespUpdate, ctx: Ctx = Depends(get_ctx)):
    r = get_or_404(ctx, Responsibility, rid)
    require_in_scope(ctx, "org.manage", _owner_unit(ctx.db, r.owner_type, r.owner_id), "responsibility", r.id)
    changes = {k: v for k, v in body.model_dump(exclude_unset=True).items() if getattr(r, k) != v}
    if not changes:
        raise Validation("لا توجد تغييرات")
    if changes.get("shared_with_unit_id") and not ctx.db.get(OrgUnit, changes["shared_with_unit_id"]):
        raise Validation("الوحدة المشاركة غير موجودة")
    old = {k: getattr(r, k) for k in changes}
    for k, v in changes.items():
        setattr(r, k, v)
    ctx.audit("org.responsibility.update", "responsibility", r.id, old=old, new=changes)
    ctx.commit()
    return resp_out(ctx.db, [r])[0]


@router.delete("/responsibilities/{rid}")
def retire_responsibility(rid: str, ctx: Ctx = Depends(get_ctx)):
    """Marks the responsibility inactive (kept for history)."""
    r = get_or_404(ctx, Responsibility, rid)
    require_in_scope(ctx, "org.manage", _owner_unit(ctx.db, r.owner_type, r.owner_id), "responsibility", r.id)
    if r.status != "active":
        raise Conflict("المسؤولية غير نشطة بالفعل")
    r.status = "inactive"
    ctx.audit("org.responsibility.retire", "responsibility", r.id, old={"status": "active"}, new={"status": "inactive"})
    ctx.commit()
    return {"ok": True}


# -------------------------------------------------------------- org chart -----
def active_relations(db, at: date | None = None, relation_type: str | None = None, employee_id: str | None = None):
    at = at or date.today()
    stmt = select(OrgRelation).where(OrgRelation.status.in_(("active", "ended")),
                                     _active_on(OrgRelation.start_date, OrgRelation.end_date, at))
    if at == date.today():
        stmt = stmt.where(OrgRelation.status == "active")
    if relation_type:
        stmt = stmt.where(OrgRelation.relation_type == relation_type)
    if employee_id:
        stmt = stmt.where(or_(OrgRelation.party_a_id == employee_id, OrgRelation.party_b_id == employee_id))
    return db.execute(stmt).scalars().all()


@router.get("/chart")
def org_chart(ctx: Ctx = Depends(get_ctx), relation_type: str = "administrative_reporting", unit_id: str | None = None):
    ctx.require("org.view")
    if relation_type not in RELATION_TYPES:
        raise Validation("نوع العلاقة غير صالح", {"allowed": RELATION_TYPES})
    db = ctx.db
    stmt = select(Employee.id).where(Employee.employment_status == "active")
    if unit_id:
        stmt = stmt.where(Employee.primary_org_unit_id.in_(ctx.org.subtree(unit_id)))
    ids = set(db.execute(stmt).scalars())
    rels = [r for r in active_relations(db, relation_type=relation_type) if r.party_a_id in ids or r.party_b_id in ids]
    superiors: dict[str, list[str]] = {}
    peers: dict[str, list[str]] = {}
    for r in rels:
        if relation_type == "coordination":
            peers.setdefault(r.party_a_id, []).append(r.party_b_id)
            peers.setdefault(r.party_b_id, []).append(r.party_a_id)
        else:
            superiors.setdefault(r.party_a_id, []).append(r.party_b_id)
    outside = {m for e in ids for m in superiors.get(e, []) if m not in ids}
    briefs = emp_briefs(db, ids | outside)
    nodes = []
    for eid in sorted(ids, key=lambda i: ((briefs[i]["admin_level"] or 99), briefs[i]["name"])):
        sup = superiors.get(eid, [])
        inside = [m for m in sup if m in ids]
        nodes.append({**briefs[eid], "manager_id": inside[0] if inside else None, "manager_ids": sup,
                      "external_manager": briefs.get(sup[0]) if sup and not inside else None,
                      "peers": peers.get(eid, []) if relation_type == "coordination" else []})
    return {"relation_type": relation_type, "unit_id": unit_id, "nodes": nodes}


@router.get("/history")
def org_history(at: date, ctx: Ctx = Depends(get_ctx)):
    """The structure as it stood on `at`: units by validity dates, assignments by start/end dates."""
    ctx.require("org.view")
    db = ctx.db
    eod = datetime.combine(at + timedelta(days=1), time())
    units = db.execute(select(OrgUnit).where(
        or_(and_(OrgUnit.valid_from.is_not(None), OrgUnit.valid_from <= at), and_(OrgUnit.valid_from.is_(None), OrgUnit.created_at < eod)),
        or_(OrgUnit.valid_to.is_(None), OrgUnit.valid_to >= at)).order_by(OrgUnit.sort_order, OrgUnit.name_ar)).scalars().all()
    assigns = db.execute(select(EmployeePosition).where(EmployeePosition.start_date <= at, or_(
        EmployeePosition.end_date.is_(None), EmployeePosition.end_date >= at))).scalars().all()
    pos = {p.id: p for p in db.execute(select(Position).where(Position.id.in_({a.position_id for a in assigns}))).scalars()} if assigns else {}
    names = emp_names(db, [a.employee_id for a in assigns])
    mgrs = emp_names(db, [u.manager_employee_id for u in units])
    nodes = {u.id: {**unit_out(u, mgrs), "assignments": [], "children": []} for u in units}
    for a in assigns:
        if a.org_unit_id in nodes:
            p = pos.get(a.position_id)
            nodes[a.org_unit_id]["assignments"].append({
                "employee_id": a.employee_id, "employee_name": names.get(a.employee_id), "position_id": a.position_id,
                "position_title": p.title_ar if p else None, "admin_level": p.admin_level if p else None,
                "assignment_type": a.assignment_type, "is_primary": a.is_primary,
                "start_date": iso(a.start_date), "end_date": iso(a.end_date)})
    roots = []
    for u in units:
        (nodes[u.parent_id]["children"] if u.parent_id in nodes else roots).append(nodes[u.id])
    rels = [r for r in active_relations(db, at=at) if r.created_at < eod]
    return {"at": iso(at), "units": roots, "relations": relation_out(db, rels)}


# ------------------------------------------------------------ person card -----
@router.get("/people/{employee_id}/card")
def person_card(employee_id: str, ctx: Ctx = Depends(get_ctx)):
    """Who directs whom: position, managers, subordinates, typed relations, departments dealt with and limits of authority."""
    ctx.require("org.view")
    db = ctx.db
    emp = get_or_404(ctx, Employee, employee_id)
    today = date.today()
    rels = active_relations(db, employee_id=emp.id)
    ups = {t: [r for r in rels if r.relation_type == t and r.party_a_id == emp.id] for t in RELATION_TYPES}
    downs = {t: [r for r in rels if r.relation_type == t and r.party_b_id == emp.id] for t in RELATION_TYPES}
    mgr_id = ups["administrative_reporting"][0].party_b_id if ups["administrative_reporting"] else None
    higher_id = None
    if mgr_id:
        hr = db.execute(select(OrgRelation.party_b_id).where(
            OrgRelation.relation_type == "administrative_reporting", OrgRelation.party_a_id == mgr_id,
            OrgRelation.status == "active")).first()
        higher_id = hr[0] if hr else None
    unit = db.get(OrgUnit, emp.primary_org_unit_id) if emp.primary_org_unit_id else None
    pos = db.get(Position, emp.primary_position_id) if emp.primary_position_id else None
    others = [r.party_b_id for v in ups.values() for r in v] + [r.party_a_id for v in downs.values() for r in v]
    briefs = emp_briefs(db, [emp.id, mgr_id, higher_id, unit.manager_employee_id if unit else None] + others)

    def rel_item(r: OrgRelation, other: str) -> dict:
        return {"relation_id": r.id, "employee": briefs.get(other), "scope_note": r.scope_note,
                "source_type": r.source_type, "source_ref": r.source_ref, "start_date": iso(r.start_date), "end_date": iso(r.end_date)}

    relations = {t: {"up": [rel_item(r, r.party_b_id) for r in ups[t]], "down": [rel_item(r, r.party_a_id) for r in downs[t]]}
                 for t in RELATION_TYPES}
    pos_ids = current_position_ids(db, emp.id, today)
    resp = db.execute(select(Responsibility).where(Responsibility.status == "active", or_(
        and_(Responsibility.owner_type == "employee", Responsibility.owner_id == emp.id),
        and_(Responsibility.owner_type == "position", Responsibility.owner_id.in_(pos_ids or {"-"}))))).scalars().all()
    drels = db.execute(select(DepartmentRelation).where(DepartmentRelation.status == "active", or_(
        DepartmentRelation.unit_a_id == emp.primary_org_unit_id, DepartmentRelation.unit_b_id == emp.primary_org_unit_id))).scalars().all() \
        if emp.primary_org_unit_id else []
    authorities = None
    own = ctx.employee is not None and ctx.employee.id == emp.id
    if own or ctx.can_any_scope("authority.view"):
        conds = [Authority.employee_id == emp.id]
        if pos_ids:
            conds.append(Authority.position_id.in_(pos_ids))
        auths = [a for a in db.execute(select(Authority).where(Authority.status == "active", or_(*conds))).scalars()
                 if authority_active(a, today)]
        authorities = {t: [] for t in AUTHORITY_TYPES}
        for d in authority_out(db, auths):
            authorities.setdefault(d["authority_type"], []).append(d)
    return {
        "employee": {**briefs.get(emp.id, {}), "email": emp.email, "phone": emp.phone, "work_location": emp.work_location,
                     "responsibilities": emp.responsibilities},
        "position": {"id": pos.id, "title": pos.title_ar, "title_en": pos.title_en, "admin_level": pos.admin_level,
                     "is_manager": pos.is_manager, "responsibilities": pos.responsibilities, "status": pos.status} if pos else None,
        "unit": {"id": unit.id, "name": unit.name_ar, "status": unit.status, "manager": briefs.get(unit.manager_employee_id)} if unit else None,
        "responsibility_items": resp_out(db, resp),
        "direct_manager": briefs.get(mgr_id), "higher_manager": briefs.get(higher_id),
        "subordinates": [briefs.get(r.party_a_id) for r in downs["administrative_reporting"]],
        "relations": relations,
        "departments": dept_rel_out(db, drels, emp.primary_org_unit_id),
        "authorities": authorities,
    }


# ------------------------------------------------------------- authorities ----
class AuthorityIn(BaseModel):
    employee_id: str | None = None
    position_id: str | None = None
    authority_type: str
    action_code: str = Field(min_length=1, max_length=120, pattern=r"^[a-z0-9_.*]+$")
    action_label_ar: str | None = Field(default=None, max_length=300)
    scope_org_unit_id: str | None = None
    include_subunits: bool = True
    limits: dict = Field(default_factory=dict)
    requires_higher_approval: bool = False
    source_type: str = "decision"
    source_ref: str | None = Field(default=None, max_length=190)
    delegated_from_id: str | None = None
    start_date: date | None = None
    end_date: date | None = None
    notes: str | None = None


class AuthorityUpdate(BaseModel):
    authority_type: str | None = None
    action_code: str | None = Field(default=None, min_length=1, max_length=120, pattern=r"^[a-z0-9_.*]+$")
    action_label_ar: str | None = Field(default=None, max_length=300)
    scope_org_unit_id: str | None = None
    include_subunits: bool | None = None
    limits: dict | None = None
    requires_higher_approval: bool | None = None
    source_type: str | None = None
    source_ref: str | None = Field(default=None, max_length=190)
    start_date: date | None = None
    end_date: date | None = None
    notes: str | None = None


def _validate_authority(ctx: Ctx, d: dict) -> None:
    db = ctx.db
    if bool(d.get("employee_id")) == bool(d.get("position_id")):
        raise Validation("حدد صاحب السلطة: موظفًا أو منصبًا (أحدهما فقط)")
    if d.get("employee_id") and not db.get(Employee, d["employee_id"]):
        raise Validation("الموظف غير موجود")
    if d.get("position_id") and not db.get(Position, d["position_id"]):
        raise Validation("المنصب غير موجود")
    if d.get("authority_type") not in AUTHORITY_TYPES:
        raise Validation("نوع السلطة غير صالح", {"allowed": AUTHORITY_TYPES})
    if d.get("source_type") not in AUTHORITY_SOURCES:
        raise Validation("مصدر السلطة غير صالح", {"allowed": AUTHORITY_SOURCES})
    if d.get("scope_org_unit_id") and not db.get(OrgUnit, d["scope_org_unit_id"]):
        raise Validation("وحدة النطاق غير موجودة")
    if d.get("start_date") and d.get("end_date") and d["end_date"] < d["start_date"]:
        raise Validation("تاريخ الانتهاء يسبق تاريخ البدء")
    lim = d.get("limits") or {}
    for k in ("max_confidentiality_rank", "max_amount"):
        if lim.get(k) is not None:
            try:
                float(lim[k])
            except (TypeError, ValueError):
                raise Validation(f"قيمة الحد {k} يجب أن تكون رقمية")
    if d.get("delegated_from_id"):
        parent = db.get(Authority, d["delegated_from_id"])
        if not parent or parent.status != "active":
            raise Validation("السلطة الأصلية للتفويض غير موجودة أو غير سارية")
        if not _code_matches(parent.action_code, d["action_code"]):
            raise Validation("لا يمكن تفويض إجراء خارج نطاق السلطة الأصلية")
        if parent.scope_org_unit_id and not _covers(ctx.org, parent, d.get("scope_org_unit_id")):
            raise Validation("نطاق التفويض يتجاوز نطاق السلطة الأصلية")


def authority_out(db, items: list[Authority]) -> list[dict]:
    pos = {p.id: p for p in db.execute(select(Position).where(Position.id.in_({a.position_id for a in items if a.position_id}))).scalars()} \
        if any(a.position_id for a in items) else {}
    occ = occupants(db, pos.keys())
    names = emp_names(db, [a.employee_id for a in items] + [e for v in occ.values() for e in v])
    units = unit_names(db, [a.scope_org_unit_id for a in items])
    users = user_names(db, [a.created_by for a in items] + [a.approved_by for a in items])
    today = date.today()
    out = []
    for a in items:
        if a.employee_id:
            holder = {"type": "employee", "id": a.employee_id, "name": names.get(a.employee_id)}
        else:
            p = pos.get(a.position_id)
            holder = {"type": "position", "id": a.position_id, "name": p.title_ar if p else None,
                      "occupants": [{"id": e, "name": names.get(e)} for e in occ.get(a.position_id, [])]}
        out.append({**row(a), "holder": holder, "scope_unit_name": units.get(a.scope_org_unit_id) if a.scope_org_unit_id else "كامل المؤسسة",
                    "created_by_name": users.get(a.created_by), "approved_by_name": users.get(a.approved_by),
                    "effective": authority_active(a, today)})
    return out


@authority_router.get("")
def list_authorities(ctx: Ctx = Depends(get_ctx), page: Page = Depends(), employee_id: str | None = None,
                     unit_id: str | None = None, action_code: str | None = None, status: str | None = None,
                     authority_type: str | None = None):
    ctx.require("authority.view")
    stmt = select(Authority).order_by(Authority.created_at.desc())
    if employee_id:
        pos_ids = current_position_ids(ctx.db, employee_id)
        stmt = stmt.where(or_(Authority.employee_id == employee_id, Authority.position_id.in_(pos_ids or {"-"})))
    if unit_id:
        stmt = stmt.where(Authority.scope_org_unit_id == unit_id)
    if action_code:
        stmt = stmt.where(Authority.action_code.ilike(like(action_code)))
    if status:
        stmt = stmt.where(Authority.status == status)
    if authority_type:
        stmt = stmt.where(Authority.authority_type == authority_type)
    rows_, total = page.apply(ctx.db, stmt)
    return page.wrap(authority_out(ctx.db, [r[0] for r in rows_]), total)


@authority_router.get("/{aid}")
def get_authority(aid: str, ctx: Ctx = Depends(get_ctx)):
    ctx.require("authority.view")
    a = get_or_404(ctx, Authority, aid)
    delegations = ctx.db.execute(select(Authority).where(Authority.delegated_from_id == a.id)).scalars().all()
    return {**authority_out(ctx.db, [a])[0], "delegations": authority_out(ctx.db, delegations)}


@authority_router.post("")
def create_authority(body: AuthorityIn, ctx: Ctx = Depends(get_ctx)):
    require_in_scope(ctx, "authority.manage", body.scope_org_unit_id, "authority", None)
    data = body.model_dump()
    if data["delegated_from_id"]:
        data["source_type"] = "delegation"
    _validate_authority(ctx, data)
    a = Authority(**data, status="draft", created_by=ctx.uid)
    ctx.db.add(a)
    ctx.db.flush()
    ctx.audit("authority.create", "authority", a.id, new={k: iso(v) for k, v in data.items()})
    ctx.commit()
    return authority_out(ctx.db, [a])[0]


@authority_router.put("/{aid}")
def update_authority(aid: str, body: AuthorityUpdate, ctx: Ctx = Depends(get_ctx)):
    a = get_or_404(ctx, Authority, aid)
    require_in_scope(ctx, "authority.manage", a.scope_org_unit_id, "authority", a.id)
    if a.status in ("revoked", "expired"):
        raise Conflict("لا يمكن تعديل سلطة ملغاة أو منتهية")
    changes = {k: v for k, v in body.model_dump(exclude_unset=True).items() if getattr(a, k) != v}
    if not changes:
        raise Validation("لا توجد تغييرات")
    if "scope_org_unit_id" in changes:
        require_in_scope(ctx, "authority.manage", changes["scope_org_unit_id"], "authority", a.id)
    merged = {**row(a), **changes, "start_date": changes.get("start_date", a.start_date), "end_date": changes.get("end_date", a.end_date)}
    _validate_authority(ctx, merged)
    old = {k: iso(getattr(a, k)) for k in changes}
    old["status"] = a.status
    for k, v in changes.items():
        setattr(a, k, v)
    a.status, a.approved_by, a.approved_at = "draft", None, None  # a changed authority needs fresh approval
    ctx.audit("authority.update", "authority", a.id, old=old, new={**{k: iso(v) for k, v in changes.items()}, "status": "draft"})
    ctx.commit()
    return authority_out(ctx.db, [a])[0]


class AuthorityApproveIn(BaseModel):
    reason: str = Field(min_length=3, max_length=2000)
    source_ref: str = Field(min_length=2, max_length=190)


def _is_own_authority(ctx: Ctx, a: Authority) -> bool:
    if ctx.employee is None:
        return False
    return a.employee_id == ctx.employee.id or (a.position_id is not None and a.position_id in ctx.position_ids)


@authority_router.post("/{aid}/approve")
def approve_authority(aid: str, body: AuthorityApproveIn, ctx: Ctx = Depends(get_ctx)):
    a = get_or_404(ctx, Authority, aid)
    require_in_scope(ctx, "authority.approve", a.scope_org_unit_id, "authority", a.id)
    if a.status not in ("draft", "suspended"):
        raise Conflict("السلطة ليست في حالة تسمح بالاعتماد")
    if _is_own_authority(ctx, a):
        ctx.deny("authority:self_approval", "authority", a.id)
        raise Forbidden("لا يمكنك اعتماد سلطة ممنوحة لك أو لمنصبك", "self_approval")
    if a.created_by == ctx.uid:
        ctx.deny("authority:maker_checker", "authority", a.id)
        raise Forbidden("لا يمكن لمُدخل السلطة اعتمادها بنفسه (الفصل بين الإدخال والاعتماد)", "maker_checker")
    if a.end_date and a.end_date < date.today():
        raise Conflict("انتهت مدة هذه السلطة")
    require_recent_mfa(ctx)
    old = {"status": a.status, "source_ref": a.source_ref}
    a.status, a.approved_by, a.approved_at, a.source_ref = "active", ctx.uid, utcnow(), body.source_ref.strip()
    holders = [a.employee_id] if a.employee_id else occupants(ctx.db, [a.position_id]).get(a.position_id, [])
    if holders:
        uids = ctx.db.execute(select(User.id).where(User.employee_id.in_(holders))).scalars().all()
        signals.notify(ctx.db, uids, "security.alert", "اعتماد سلطة رسمية لك", a.action_label_ar or a.action_code,
                       link="/authority", entity_type="authority", entity_id=a.id)
    signals.emit(ctx.db, "authority.approved", {"authority_id": a.id, "action_code": a.action_code})
    ctx.audit("authority.approve", "authority", a.id, old=old, new={"status": "active", "source_ref": a.source_ref}, reason=body.reason)
    ctx.commit()
    return authority_out(ctx.db, [a])[0]


@authority_router.post("/{aid}/suspend")
def suspend_authority(aid: str, body: ReasonIn, ctx: Ctx = Depends(get_ctx)):
    a = get_or_404(ctx, Authority, aid)
    if not (can_in_scope(ctx, "authority.approve", a.scope_org_unit_id) or can_in_scope(ctx, "authority.manage", a.scope_org_unit_id)):
        ctx.deny("perm:authority.approve", "authority", a.id)
        raise Forbidden(details={"permission": "authority.approve"})
    if a.status != "active":
        raise Conflict("يمكن إيقاف السلطات السارية فقط")
    a.status = "suspended"
    ctx.audit("authority.suspend", "authority", a.id, old={"status": "active"}, new={"status": "suspended"}, reason=body.reason)
    ctx.commit()
    return authority_out(ctx.db, [a])[0]


@authority_router.post("/{aid}/revoke")
def revoke_authority(aid: str, body: ReasonIn, ctx: Ctx = Depends(get_ctx)):
    a = get_or_404(ctx, Authority, aid)
    require_in_scope(ctx, "authority.approve", a.scope_org_unit_id, "authority", a.id)
    if a.status in ("revoked", "expired"):
        raise Conflict("السلطة ملغاة أو منتهية بالفعل")
    today = date.today()
    revoked = []
    stack = [a]
    while stack:  # delegations derived from a revoked authority fall with it
        cur = stack.pop()
        if cur.status in ("revoked", "expired"):
            continue
        cur.status = "revoked"
        if not cur.end_date or cur.end_date > today:
            cur.end_date = today
        revoked.append(cur.id)
        stack.extend(ctx.db.execute(select(Authority).where(Authority.delegated_from_id == cur.id)).scalars().all())
    ctx.audit("authority.revoke", "authority", a.id, new={"status": "revoked", "revoked": revoked}, reason=body.reason)
    ctx.commit()
    return authority_out(ctx.db, [a])[0]
