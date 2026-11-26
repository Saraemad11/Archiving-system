"""HR: attendance, leave (requests run through the workflow engine), performance reviews and HR statistics."""
from __future__ import annotations

from datetime import date, datetime, timedelta

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select

from ..core import signals
from ..core.context import Ctx, get_ctx
from ..core.errors import Conflict, Forbidden, NotFound, Validation
from ..models import (Attendance, Employee, LeaveBalance, LeaveRequest, LeaveType, PerformanceReview, Request, User,
                      utcnow)
from ..services import hr as hr_svc  # noqa: F401  (registers the hr_leave workflow hook)
from ..services import workflow as wf
from ..services.requests import can_view_request, create_request
from .common import Page, iso, row, unit_names, user_names
from .org import can_in_scope, emp_names, require_in_scope

router = APIRouter(prefix="/hr", tags=["hr"])

ATTENDANCE_STATUSES = ("present", "late", "absent", "leave", "remote", "holiday")


def _employee(ctx: Ctx, eid: str | None) -> Employee:
    emp = ctx.db.get(Employee, eid) if eid else None
    if emp is None:
        raise NotFound("الموظف غير موجود")
    return emp


def _me(ctx: Ctx) -> Employee:
    if ctx.employee is None:
        raise Validation("حسابك غير مرتبط بسجل موظف", code="no_employee")
    return ctx.employee


def _is_me(ctx: Ctx, employee_id: str) -> bool:
    return ctx.employee is not None and ctx.employee.id == employee_id


def _scope_filter(ctx: Ctx, perms: tuple[str, ...], col):
    """Rows visible through any of `perms` (None = no restriction) plus the caller's own."""
    units: set | None = set()
    for p in perms:
        u = ctx.units_for(p)
        if u is None:
            return None
        units |= u
    sub = select(Employee.id).where(Employee.primary_org_unit_id.in_(units)).correlate(None) if units else None
    own = [col == ctx.employee.id] if ctx.employee is not None else []
    parts = ([col.in_(sub)] if sub is not None else []) + own
    return or_(*parts) if parts else col == "-"


# -------------------------------------------------------------- attendance ---
class AttendanceIn(BaseModel):
    employee_id: str
    work_date: date
    check_in: datetime | None = None
    check_out: datetime | None = None
    status: str = "present"
    notes: str | None = Field(default=None, max_length=2000)


def attendance_out(db, items: list[Attendance]) -> list[dict]:
    names = emp_names(db, [a.employee_id for a in items])
    emp_unit = dict(db.execute(select(Employee.id, Employee.primary_org_unit_id).where(
        Employee.id.in_({a.employee_id for a in items}))).all()) if items else {}
    from ..models import OrgUnit
    unit_name = dict(db.execute(select(OrgUnit.id, OrgUnit.name_ar).where(OrgUnit.id.in_({u for u in emp_unit.values() if u}))).all()) if emp_unit else {}
    out = []
    for a in items:
        hours = round((a.check_out - a.check_in).total_seconds() / 3600, 2) if a.check_in and a.check_out else None
        out.append({**row(a), "employee_name": names.get(a.employee_id), "hours": hours,
                    "unit_id": emp_unit.get(a.employee_id), "unit_name": unit_name.get(emp_unit.get(a.employee_id))})
    return out


@router.post("/attendance")
def record_attendance(body: AttendanceIn, ctx: Ctx = Depends(get_ctx)):
    db = ctx.db
    emp = _employee(ctx, body.employee_id)
    require_in_scope(ctx, "hr.attendance.manage", emp.primary_org_unit_id, "attendance", None)
    if body.status not in ATTENDANCE_STATUSES:
        raise Validation("حالة الحضور غير صالحة", {"allowed": ATTENDANCE_STATUSES})
    if body.check_in and body.check_out and body.check_out < body.check_in:
        raise Validation("وقت الانصراف يسبق وقت الحضور")
    a = db.execute(select(Attendance).where(Attendance.employee_id == emp.id, Attendance.work_date == body.work_date)).scalar_one_or_none()
    old = row(a, ("check_in", "check_out", "status", "notes", "source")) if a else None
    if a is None:
        a = Attendance(employee_id=emp.id, work_date=body.work_date)
        db.add(a)
    for k in ("check_in", "check_out", "status", "notes"):
        setattr(a, k, getattr(body, k))
    a.source, a.recorded_by = "manual", ctx.uid
    db.flush()
    ctx.audit("hr.attendance.record", "attendance", a.id, old=old, new={k: iso(v) for k, v in body.model_dump().items()})
    ctx.commit()
    return attendance_out(db, [a])[0]


@router.get("/attendance/today")
def my_attendance_today(ctx: Ctx = Depends(get_ctx)):
    emp = _me(ctx)
    a = ctx.db.execute(select(Attendance).where(Attendance.employee_id == emp.id, Attendance.work_date == date.today())).scalar_one_or_none()
    return attendance_out(ctx.db, [a])[0] if a else None


@router.post("/attendance/check-in")
def check_in(ctx: Ctx = Depends(get_ctx)):
    db, emp = ctx.db, _me(ctx)
    today = date.today()
    a = db.execute(select(Attendance).where(Attendance.employee_id == emp.id, Attendance.work_date == today)).scalar_one_or_none()
    if a and a.check_in:
        raise Conflict("تم تسجيل الحضور اليوم بالفعل")
    if a is None:
        a = Attendance(employee_id=emp.id, work_date=today, status="present")
        db.add(a)
    a.check_in, a.source, a.recorded_by = utcnow(), "self", ctx.uid
    db.flush()
    ctx.audit("hr.attendance.check_in", "attendance", a.id, new={"check_in": iso(a.check_in)})
    ctx.commit()
    return attendance_out(db, [a])[0]


@router.post("/attendance/check-out")
def check_out(ctx: Ctx = Depends(get_ctx)):
    db, emp = ctx.db, _me(ctx)
    a = db.execute(select(Attendance).where(Attendance.employee_id == emp.id, Attendance.work_date == date.today())).scalar_one_or_none()
    if not a or not a.check_in:
        raise Conflict("لم يتم تسجيل الحضور اليوم")
    if a.check_out:
        raise Conflict("تم تسجيل الانصراف اليوم بالفعل")
    a.check_out, a.recorded_by = utcnow(), ctx.uid
    ctx.audit("hr.attendance.check_out", "attendance", a.id, new={"check_out": iso(a.check_out)})
    ctx.commit()
    return attendance_out(db, [a])[0]


@router.get("/attendance")
def list_attendance(ctx: Ctx = Depends(get_ctx), page: Page = Depends(), date_from: date | None = None, date_to: date | None = None,
                    unit_id: str | None = None, employee_id: str | None = None, status: str | None = None, q: str | None = None):
    """Holders of hr.attendance.view see their scope; everyone else sees only their own records."""
    date_to = date_to or date.today()
    date_from = date_from or date_to - timedelta(days=30)
    stmt = select(Attendance).where(Attendance.work_date >= date_from, Attendance.work_date <= date_to)
    if ctx.can_any_scope("hr.attendance.view"):
        cond = _scope_filter(ctx, ("hr.attendance.view",), Attendance.employee_id)
        if cond is not None:
            stmt = stmt.where(cond)
    else:
        stmt = stmt.where(Attendance.employee_id == _me(ctx).id)
    if unit_id:
        stmt = stmt.where(Attendance.employee_id.in_(select(Employee.id).where(Employee.primary_org_unit_id.in_(ctx.org.subtree(unit_id)))))
    if employee_id:
        stmt = stmt.where(Attendance.employee_id == employee_id)
    if q:
        from .common import like
        stmt = stmt.where(Attendance.employee_id.in_(select(Employee.id).where(
            Employee.full_name_ar.ilike(like(q)) | Employee.employee_no.ilike(like(q)))))
    if status:
        stmt = stmt.where(Attendance.status == status)
    rows_, total = page.apply(ctx.db, stmt.order_by(Attendance.work_date.desc()))
    return page.wrap(attendance_out(ctx.db, [r[0] for r in rows_]), total)


def _month_range(month: str | None) -> tuple[date, date]:
    try:
        y, m = (int(x) for x in (month or date.today().strftime("%Y-%m")).split("-"))
        start = date(y, m, 1)
    except (ValueError, TypeError):
        raise Validation("صيغة الشهر يجب أن تكون YYYY-MM")
    end = (date(y + 1, 1, 1) if m == 12 else date(y, m + 1, 1)) - timedelta(days=1)
    return start, end


@router.get("/attendance/summary")
def attendance_summary(ctx: Ctx = Depends(get_ctx), month: str | None = None, unit_id: str | None = None):
    ctx.require("hr.attendance.view")
    db = ctx.db
    start, end = _month_range(month)
    emp_stmt = select(Employee).where(Employee.employment_status == "active")
    cond = _scope_filter(ctx, ("hr.attendance.view",), Employee.id)
    if cond is not None:
        emp_stmt = emp_stmt.where(cond)
    if unit_id:
        emp_stmt = emp_stmt.where(Employee.primary_org_unit_id.in_(ctx.org.subtree(unit_id)))
    emps = db.execute(emp_stmt.order_by(Employee.full_name_ar)).scalars().all()
    recs = db.execute(select(Attendance).where(Attendance.employee_id.in_([e.id for e in emps]),
                                               Attendance.work_date >= start, Attendance.work_date <= end)).scalars().all() if emps else []
    by_emp: dict[str, list[Attendance]] = {}
    for a in recs:
        by_emp.setdefault(a.employee_id, []).append(a)
    units = unit_names(db, [e.primary_org_unit_id for e in emps])
    rows_out, totals = [], {s: 0 for s in ATTENDANCE_STATUSES}
    for e in emps:
        items = by_emp.get(e.id, [])
        counts = {s: sum(1 for a in items if a.status == s) for s in ATTENDANCE_STATUSES}
        for s, n in counts.items():
            totals[s] += n
        hours = sum((a.check_out - a.check_in).total_seconds() / 3600 for a in items if a.check_in and a.check_out)
        rows_out.append({"employee_id": e.id, "employee_name": e.full_name_ar, "unit_name": units.get(e.primary_org_unit_id),
                         "records": len(items), "by_status": counts, "total_hours": round(hours, 2)})
    return {"month": start.strftime("%Y-%m"), "working_days": hr_svc.working_days(start, end), "employees": rows_out, "totals": totals}


# ------------------------------------------------------------------- leave ---
@router.get("/leave-types")
def leave_types(ctx: Ctx = Depends(get_ctx), include_inactive: bool = False):
    stmt = select(LeaveType).order_by(LeaveType.name_ar)
    if not include_inactive:
        stmt = stmt.where(LeaveType.is_active.is_(True))
    return [row(t) for t in ctx.db.execute(stmt).scalars()]


def _leave_scope_check(ctx: Ctx, emp: Employee) -> None:
    if not _is_me(ctx, emp.id):
        require_in_scope(ctx, "hr.leave.manage", emp.primary_org_unit_id, "employee", emp.id)


@router.get("/leave-balances")
def leave_balances(ctx: Ctx = Depends(get_ctx), employee_id: str | None = None, year: int | None = None):
    emp = _employee(ctx, employee_id) if employee_id else _me(ctx)
    _leave_scope_check(ctx, emp)
    year = year or date.today().year
    types = ctx.db.execute(select(LeaveType).where(LeaveType.is_active.is_(True)).order_by(LeaveType.name_ar)).scalars().all()
    return {"employee_id": emp.id, "employee_name": emp.full_name_ar, "year": year,
            "balances": [hr_svc.balance_summary(ctx.db, emp.id, t, year) for t in types]}


class BalanceIn(BaseModel):
    employee_id: str
    leave_type_id: str
    year: int = Field(ge=2000, le=2100)
    entitled_days: float = Field(ge=0, le=366)
    adjusted_days: float = Field(default=0, ge=-366, le=366)
    reason: str = Field(min_length=3, max_length=2000)


@router.put("/leave-balances")
def set_leave_balance(body: BalanceIn, ctx: Ctx = Depends(get_ctx)):
    emp = _employee(ctx, body.employee_id)
    require_in_scope(ctx, "hr.leave.manage", emp.primary_org_unit_id, "employee", emp.id)
    lt = ctx.db.get(LeaveType, body.leave_type_id)
    if not lt:
        raise NotFound("نوع الإجازة غير موجود")
    b = hr_svc.get_balance(ctx.db, emp.id, lt, body.year, create=True)
    old = {"entitled_days": b.entitled_days, "adjusted_days": b.adjusted_days}
    b.entitled_days, b.adjusted_days = body.entitled_days, body.adjusted_days
    ctx.audit("hr.leave.balance", "leave_balance", b.id, old=old,
              new={"entitled_days": b.entitled_days, "adjusted_days": b.adjusted_days}, reason=body.reason)
    ctx.commit()
    return hr_svc.balance_summary(ctx.db, emp.id, lt, body.year)


class LeaveIn(BaseModel):
    leave_type_id: str
    start_date: date
    end_date: date
    reason: str | None = Field(default=None, max_length=2000)
    employee_id: str | None = None  # HR may file on behalf of an employee


def leave_out(db, items: list[LeaveRequest]) -> list[dict]:
    names = emp_names(db, [lv.employee_id for lv in items])
    types = {t.id: t for t in db.execute(select(LeaveType)).scalars()}
    reqs = {r.id: r for r in db.execute(select(Request).where(Request.id.in_([lv.request_id for lv in items if lv.request_id]))).scalars()} \
        if items else {}
    users = user_names(db, [lv.decided_by for lv in items])
    out = []
    for lv in items:
        t, r = types.get(lv.leave_type_id), reqs.get(lv.request_id)
        out.append({**row(lv), "employee_name": names.get(lv.employee_id), "leave_type": {"id": t.id, "code": t.code, "name_ar": t.name_ar} if t else None,
                    "request": {"id": r.id, "request_number": r.request_number, "status": r.status} if r else None,
                    "decided_by_name": users.get(lv.decided_by)})
    return out


@router.post("/leaves")
def create_leave(body: LeaveIn, ctx: Ctx = Depends(get_ctx)):
    db = ctx.db
    if body.employee_id and not _is_me(ctx, body.employee_id):
        emp = _employee(ctx, body.employee_id)
        require_in_scope(ctx, "hr.leave.manage", emp.primary_org_unit_id, "employee", emp.id)
    else:
        ctx.require("hr.leave.request")
        emp = _me(ctx)
    lt = db.get(LeaveType, body.leave_type_id)
    if not lt or not lt.is_active:
        raise Validation("نوع الإجازة غير صالح")
    if body.end_date < body.start_date:
        raise Validation("تاريخ نهاية الإجازة يسبق تاريخ بدايتها")
    if body.start_date.year != body.end_date.year:
        raise Validation("قسّم الإجازة الممتدة عبر سنتين إلى طلبين منفصلين")
    days = hr_svc.working_days(body.start_date, body.end_date)
    if days <= 0:
        raise Validation("الفترة المحددة لا تتضمن أيام عمل (الجمعة والسبت عطلة أسبوعية)")
    overlap = db.execute(select(LeaveRequest.id).where(
        LeaveRequest.employee_id == emp.id, LeaveRequest.status.in_(("pending", "approved")),
        LeaveRequest.start_date <= body.end_date, LeaveRequest.end_date >= body.start_date)).first()
    if overlap:
        raise Conflict("يوجد طلب إجازة آخر متداخل مع هذه الفترة", "leave_overlap")
    if lt.requires_balance:
        avail = hr_svc.balance_summary(db, emp.id, lt, body.start_date.year)["available_days"]
        if days > avail:
            raise Validation("رصيد الإجازة غير كافٍ", {"available_days": avail, "requested_days": days}, code="insufficient_balance")
    leave = LeaveRequest(employee_id=emp.id, leave_type_id=lt.id, start_date=body.start_date, end_date=body.end_date,
                         days=days, reason=body.reason, status="pending", created_by=ctx.uid)
    db.add(leave)
    db.flush()
    owner = db.execute(select(User.id).where(User.employee_id == emp.id, User.status == "active")).scalar_one_or_none()
    req = create_request(db, ctx, type_code="hr_leave", title=f"طلب إجازة ({lt.name_ar}) — {emp.full_name_ar}",
                         description=body.reason, owner_user_id=owner or ctx.uid, department_id=emp.primary_org_unit_id,
                         custom_fields={"leave_id": leave.id, "leave_type": lt.code, "start_date": body.start_date.isoformat(),
                                        "end_date": body.end_date.isoformat(), "days": days},
                         source=("leave", leave.id), submit=True)
    leave.request_id = req.id
    signals.activity(db, "leave", leave.id, "created", f"تقديم طلب إجازة {days} يوم", ctx.uid, request_id=req.id)
    ctx.audit("hr.leave.create", "leave_request", leave.id,
              new={"employee": emp.id, "type": lt.code, "start": iso(body.start_date), "end": iso(body.end_date), "days": days,
                   "request": req.request_number})
    ctx.commit()
    return leave_out(db, [leave])[0]


def _can_view_leave(ctx: Ctx, leave: LeaveRequest) -> bool:
    if _is_me(ctx, leave.employee_id) or leave.created_by == ctx.uid:
        return True
    emp = ctx.db.get(Employee, leave.employee_id)
    if emp and can_in_scope(ctx, "hr.leave.manage", emp.primary_org_unit_id):
        return True
    req = ctx.db.get(Request, leave.request_id) if leave.request_id else None
    return bool(req and can_view_request(ctx, req))  # e.g. the reviewing manager


@router.get("/leaves")
def list_leaves(ctx: Ctx = Depends(get_ctx), page: Page = Depends(), mine: bool = False, status: str | None = None,
                employee_id: str | None = None, unit_id: str | None = None, year: int | None = None):
    stmt = select(LeaveRequest).order_by(LeaveRequest.created_at.desc())
    if mine or not ctx.can_any_scope("hr.leave.manage"):
        stmt = stmt.where(LeaveRequest.employee_id == _me(ctx).id)
    else:
        cond = _scope_filter(ctx, ("hr.leave.manage",), LeaveRequest.employee_id)
        if cond is not None:
            stmt = stmt.where(cond)
    if status:
        stmt = stmt.where(LeaveRequest.status == status)
    if employee_id:
        stmt = stmt.where(LeaveRequest.employee_id == employee_id)
    if unit_id:
        stmt = stmt.where(LeaveRequest.employee_id.in_(select(Employee.id).where(Employee.primary_org_unit_id.in_(ctx.org.subtree(unit_id)))))
    if year:
        stmt = stmt.where(LeaveRequest.start_date >= date(year, 1, 1), LeaveRequest.start_date <= date(year, 12, 31))
    rows_, total = page.apply(ctx.db, stmt)
    return page.wrap(leave_out(ctx.db, [r[0] for r in rows_]), total)


@router.get("/leaves/{lid}")
def get_leave(lid: str, ctx: Ctx = Depends(get_ctx)):
    leave = ctx.db.get(LeaveRequest, lid)
    if not leave or not _can_view_leave(ctx, leave):
        raise NotFound()
    return leave_out(ctx.db, [leave])[0]


class CancelIn(BaseModel):
    reason: str = Field(min_length=3, max_length=2000)


@router.post("/leaves/{lid}/cancel")
def cancel_leave(lid: str, body: CancelIn, ctx: Ctx = Depends(get_ctx)):
    db = ctx.db
    leave = db.get(LeaveRequest, lid)
    if not leave or not _can_view_leave(ctx, leave):
        raise NotFound()
    if not (_is_me(ctx, leave.employee_id) or leave.created_by == ctx.uid):
        emp = db.get(Employee, leave.employee_id)
        require_in_scope(ctx, "hr.leave.manage", emp.primary_org_unit_id if emp else None, "leave_request", leave.id)
    if leave.status != "pending":
        raise Conflict("يمكن إلغاء طلبات الإجازة قيد الانتظار فقط")
    req = db.get(Request, leave.request_id) if leave.request_id else None
    if req is not None:
        wf.cancel(db, ctx, req, body.reason)  # the hr_leave hook marks the leave cancelled
        signals.activity(db, "request", req.id, "cancelled", "إلغاء طلب الإجازة بواسطة مقدمه", ctx.uid, request_id=req.id, reason=body.reason)
    if leave.status == "pending":
        leave.status, leave.decided_by, leave.decided_at = "cancelled", ctx.uid, utcnow()
        ctx.audit("hr.leave.cancelled", "leave_request", leave.id, old={"status": "pending"}, new={"status": "cancelled"}, reason=body.reason)
    ctx.commit()
    return leave_out(db, [leave])[0]


# ------------------------------------------------------------- performance ---
class Criterion(BaseModel):
    key: str = Field(min_length=1, max_length=40)
    label: str = Field(min_length=1, max_length=190)
    weight: float = Field(gt=0, le=100)
    score: float | None = Field(default=None, ge=0, le=100)
    comment: str | None = Field(default=None, max_length=2000)


class ReviewIn(BaseModel):
    employee_id: str
    period_label: str = Field(min_length=2, max_length=60)
    period_start: date | None = None
    period_end: date | None = None
    criteria: list[Criterion] = Field(min_length=1)
    rating: str | None = Field(default=None, max_length=32)
    strengths: str | None = None
    improvements: str | None = None


class ReviewUpdate(BaseModel):
    period_label: str | None = Field(default=None, min_length=2, max_length=60)
    period_start: date | None = None
    period_end: date | None = None
    criteria: list[Criterion] | None = None
    rating: str | None = Field(default=None, max_length=32)
    strengths: str | None = None
    improvements: str | None = None


def overall_score(criteria: list[dict]) -> float | None:
    scored = [c for c in criteria if c.get("score") is not None]
    total_w = sum(c["weight"] for c in scored)
    return round(sum(c["weight"] * c["score"] for c in scored) / total_w, 2) if total_w else None


def _check_criteria(criteria: list[dict]) -> None:
    keys = [c["key"] for c in criteria]
    if len(keys) != len(set(keys)):
        raise Validation("مفاتيح معايير التقييم مكررة")


def review_out(db, items: list[PerformanceReview]) -> list[dict]:
    names = emp_names(db, [r.employee_id for r in items])
    users = user_names(db, [r.reviewer_user_id for r in items])
    return [{**row(r), "employee_name": names.get(r.employee_id), "reviewer_name": users.get(r.reviewer_user_id)} for r in items]


def _can_manage_review(ctx: Ctx, emp: Employee) -> bool:
    return can_in_scope(ctx, "hr.performance.manage", emp.primary_org_unit_id)


def _load_review(ctx: Ctx, rid: str) -> tuple[PerformanceReview, Employee]:
    r = ctx.db.get(PerformanceReview, rid)
    if not r:
        raise NotFound()
    emp = ctx.db.get(Employee, r.employee_id)
    visible = (r.reviewer_user_id == ctx.uid or can_in_scope(ctx, "hr.performance.view", emp.primary_org_unit_id)
               or _can_manage_review(ctx, emp) or (_is_me(ctx, emp.id) and r.status != "draft"))
    if not visible:
        ctx.deny("perm:hr.performance.view", "performance_review", rid)
        raise NotFound()
    return r, emp


@router.get("/performance")
def list_reviews(ctx: Ctx = Depends(get_ctx), page: Page = Depends(), employee_id: str | None = None, status: str | None = None,
                 mine: bool = False):
    stmt = select(PerformanceReview).order_by(PerformanceReview.created_at.desc())
    own = PerformanceReview.employee_id == (ctx.employee.id if ctx.employee else "-")
    if mine or not (ctx.can_any_scope("hr.performance.view") or ctx.can_any_scope("hr.performance.manage")):
        stmt = stmt.where(own, PerformanceReview.status != "draft")
    else:
        cond = _scope_filter(ctx, ("hr.performance.view", "hr.performance.manage"), PerformanceReview.employee_id)
        if cond is not None:
            stmt = stmt.where(or_(cond, PerformanceReview.reviewer_user_id == ctx.uid))
        stmt = stmt.where(or_(~own, PerformanceReview.status != "draft"))  # own drafts stay hidden until submitted
    if employee_id:
        stmt = stmt.where(PerformanceReview.employee_id == employee_id)
    if status:
        stmt = stmt.where(PerformanceReview.status == status)
    rows_, total = page.apply(ctx.db, stmt)
    return page.wrap(review_out(ctx.db, [r[0] for r in rows_]), total)


@router.get("/performance/{rid}")
def get_review(rid: str, ctx: Ctx = Depends(get_ctx)):
    r, _ = _load_review(ctx, rid)
    return review_out(ctx.db, [r])[0]


@router.post("/performance")
def create_review(body: ReviewIn, ctx: Ctx = Depends(get_ctx)):
    emp = _employee(ctx, body.employee_id)
    require_in_scope(ctx, "hr.performance.manage", emp.primary_org_unit_id, "employee", emp.id)
    if _is_me(ctx, emp.id):
        raise Forbidden("لا يمكنك تقييم أدائك بنفسك", "self_review")
    data = body.model_dump()
    _check_criteria(data["criteria"])
    if data["period_start"] and data["period_end"] and data["period_end"] < data["period_start"]:
        raise Validation("نهاية فترة التقييم تسبق بدايتها")
    r = PerformanceReview(**data, reviewer_user_id=ctx.uid, overall_score=overall_score(data["criteria"]), status="draft")
    ctx.db.add(r)
    ctx.db.flush()
    ctx.audit("hr.performance.create", "performance_review", r.id, new={"employee": emp.id, "period": r.period_label,
                                                                       "overall_score": r.overall_score})
    ctx.commit()
    return review_out(ctx.db, [r])[0]


def _require_reviewer(ctx: Ctx, r: PerformanceReview, emp: Employee) -> None:
    if r.reviewer_user_id != ctx.uid and not can_in_scope(ctx, "hr.performance.manage", None):
        ctx.deny("performance:not_reviewer", "performance_review", r.id)
        raise Forbidden("يمكن للمقيِّم أو إدارة الموارد البشرية فقط تعديل هذا التقييم")
    require_in_scope(ctx, "hr.performance.manage", emp.primary_org_unit_id, "performance_review", r.id)


@router.put("/performance/{rid}")
def update_review(rid: str, body: ReviewUpdate, ctx: Ctx = Depends(get_ctx)):
    r, emp = _load_review(ctx, rid)
    _require_reviewer(ctx, r, emp)
    if r.status != "draft":
        raise Conflict("لا يمكن تعديل تقييم بعد تقديمه")
    data = body.model_dump(exclude_unset=True)
    if not data:
        raise Validation("لا توجد تغييرات")
    if "criteria" in data:
        _check_criteria(data["criteria"])
    old = {k: iso(getattr(r, k)) for k in data}
    for k, v in data.items():
        setattr(r, k, v)
    r.overall_score = overall_score(r.criteria or [])
    ctx.audit("hr.performance.update", "performance_review", r.id, old=old, new={**{k: iso(v) for k, v in data.items()},
                                                                               "overall_score": r.overall_score})
    ctx.commit()
    return review_out(ctx.db, [r])[0]


@router.post("/performance/{rid}/submit")
def submit_review(rid: str, ctx: Ctx = Depends(get_ctx)):
    r, emp = _load_review(ctx, rid)
    _require_reviewer(ctx, r, emp)
    if r.status != "draft":
        raise Conflict("التقييم مُقدَّم بالفعل")
    missing = [c.get("label") for c in (r.criteria or []) if c.get("score") is None]
    if missing:
        raise Validation("أكمل درجات جميع المعايير قبل التقديم", {"missing": missing})
    r.status, r.overall_score = "submitted", overall_score(r.criteria or [])
    owners = ctx.db.execute(select(User.id).where(User.employee_id == emp.id)).scalars().all()
    signals.notify(ctx.db, owners, "hr.leave", f"تقييم الأداء: {r.period_label}", "يرجى الاطلاع على التقييم وتأكيد الاستلام",
                   link="/hr?tab=performance", entity_type="performance_review", entity_id=r.id)
    ctx.audit("hr.performance.submit", "performance_review", r.id, old={"status": "draft"},
              new={"status": "submitted", "overall_score": r.overall_score})
    ctx.commit()
    return review_out(ctx.db, [r])[0]


@router.post("/performance/{rid}/acknowledge")
def acknowledge_review(rid: str, ctx: Ctx = Depends(get_ctx)):
    r, emp = _load_review(ctx, rid)
    if not _is_me(ctx, emp.id):
        raise Forbidden("يؤكد الموظف صاحب التقييم فقط استلامه", "not_review_owner")
    if r.status != "submitted":
        raise Conflict("التقييم ليس في حالة تسمح بالتأكيد")
    r.status, r.acknowledged_at = "acknowledged", utcnow()
    ctx.audit("hr.performance.acknowledge", "performance_review", r.id, old={"status": "submitted"}, new={"status": "acknowledged"})
    ctx.commit()
    return review_out(ctx.db, [r])[0]


# ----------------------------------------------------------------- reports ---
HR_REPORT_PERMS = ("hr.attendance.view", "hr.leave.manage", "hr.performance.view")


@router.get("/reports/summary")
def hr_summary(ctx: Ctx = Depends(get_ctx), year: int | None = None, unit_id: str | None = None):
    ctx.require("reports.view")
    if not any(ctx.can_any_scope(p) for p in HR_REPORT_PERMS):
        ctx.deny("perm:hr.reports")
        raise Forbidden(details={"permission": "hr.attendance.view|hr.leave.manage|hr.performance.view"})
    db = ctx.db
    year = year or date.today().year
    held = tuple(p for p in HR_REPORT_PERMS if ctx.can_any_scope(p))
    scope = _scope_filter(ctx, held, Employee.id)
    emp_stmt = select(Employee)
    if scope is not None:
        emp_stmt = emp_stmt.where(scope)
    if unit_id:
        emp_stmt = emp_stmt.where(Employee.primary_org_unit_id.in_(ctx.org.subtree(unit_id)))
    emps = db.execute(emp_stmt).scalars().all()
    ids = [e.id for e in emps]
    active = [e for e in emps if e.employment_status == "active"]

    def dist(items, key):
        out: dict = {}
        for e in items:
            k = key(e) or "غير محدد"
            out[k] = out.get(k, 0) + 1
        return [{"key": k, "count": v} for k, v in sorted(out.items(), key=lambda kv: -kv[1])]

    units = unit_names(db, [e.primary_org_unit_id for e in emps])
    leaves = db.execute(select(LeaveRequest).where(LeaveRequest.employee_id.in_(ids), LeaveRequest.start_date >= date(year, 1, 1),
                                                   LeaveRequest.start_date <= date(year, 12, 31))).scalars().all() if ids else []
    types = {t.id: t.name_ar for t in db.execute(select(LeaveType)).scalars()}
    by_type: dict[str, float] = {}
    for lv in leaves:
        if lv.status == "approved":
            by_type[types.get(lv.leave_type_id, lv.leave_type_id)] = by_type.get(types.get(lv.leave_type_id, lv.leave_type_id), 0) + lv.days
    m_start, m_end = _month_range(None)
    att = db.execute(select(Attendance.status, func.count()).where(Attendance.employee_id.in_(ids), Attendance.work_date >= m_start,
                                                                     Attendance.work_date <= m_end).group_by(Attendance.status)).all() if ids else []
    used = db.execute(select(func.coalesce(func.sum(LeaveBalance.used_days), 0)).where(
        LeaveBalance.employee_id.in_(ids), LeaveBalance.year == year)).scalar() if ids else 0
    return {
        "year": year, "generated_at": iso(utcnow()),
        "employees": {"total": len(emps), "active": len(active),
                      "by_unit": [{"unit_id": d["key"], "unit_name": units.get(d["key"], d["key"]), "count": d["count"]}
                                  for d in dist(active, lambda e: e.primary_org_unit_id)],
                      "by_status": dist(emps, lambda e: e.employment_status),
                      "by_contract_type": dist(active, lambda e: e.contract_type)},
        "leave": {"requests": len(leaves), "by_status": dist(leaves, lambda lv: lv.status),
                  "approved_days_by_type": [{"type": k, "days": v} for k, v in by_type.items()],
                  "used_days_total": float(used or 0)},
        "attendance": {"month": m_start.strftime("%Y-%m"), "working_days": hr_svc.working_days(m_start, m_end),
                       "by_status": {s: n for s, n in att}},
    }
