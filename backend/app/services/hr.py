"""HR domain logic: working days, leave balances and the leave-approval workflow hook.

A leave request is approved through the generic request/workflow engine (request type
`hr_leave`); when that workflow finishes, the hook below records the outcome on the
LeaveRequest and, on approval, consumes the balance.
"""
from __future__ import annotations

from datetime import date, timedelta

from sqlalchemy import func, select

from ..core import signals
from ..models import LeaveBalance, LeaveRequest, LeaveType, User, utcnow
from .workflow import hook

# Egypt: the weekly rest days are Friday and Saturday (Python weekday: Monday=0).
WEEKEND = (4, 5)


def working_days(start: date, end: date) -> int:
    n, d = 0, start
    while d <= end:
        if d.weekday() not in WEEKEND:
            n += 1
        d += timedelta(days=1)
    return n


def get_balance(db, employee_id: str, lt: LeaveType, year: int, create: bool = False) -> LeaveBalance | None:
    b = db.execute(select(LeaveBalance).where(LeaveBalance.employee_id == employee_id, LeaveBalance.leave_type_id == lt.id,
                                              LeaveBalance.year == year)).scalar_one_or_none()
    if b is None and create:
        b = LeaveBalance(employee_id=employee_id, leave_type_id=lt.id, year=year, entitled_days=lt.annual_days or 0,
                         used_days=0, adjusted_days=0)
        db.add(b)
        db.flush()
    return b


def pending_days(db, employee_id: str, leave_type_id: str, year: int, exclude_id: str | None = None) -> float:
    q = select(func.coalesce(func.sum(LeaveRequest.days), 0)).where(
        LeaveRequest.employee_id == employee_id, LeaveRequest.leave_type_id == leave_type_id, LeaveRequest.status == "pending",
        LeaveRequest.start_date >= date(year, 1, 1), LeaveRequest.start_date <= date(year, 12, 31))
    if exclude_id:
        q = q.where(LeaveRequest.id != exclude_id)
    return float(db.execute(q).scalar() or 0)


def balance_summary(db, employee_id: str, lt: LeaveType, year: int) -> dict:
    b = get_balance(db, employee_id, lt, year)
    entitled = (b.entitled_days if b else (lt.annual_days or 0)) or 0
    adjusted = (b.adjusted_days if b else 0) or 0
    used = (b.used_days if b else 0) or 0
    pending = pending_days(db, employee_id, lt.id, year)
    return {"leave_type_id": lt.id, "code": lt.code, "name_ar": lt.name_ar, "requires_balance": lt.requires_balance,
            "year": year, "entitled_days": entitled, "adjusted_days": adjusted, "used_days": used, "pending_days": pending,
            "available_days": round(entitled + adjusted - used - pending, 2) if lt.requires_balance else None}


def _leave_for(db, req) -> LeaveRequest | None:
    if req.source_entity_type == "leave" and req.source_entity_id:
        leave = db.get(LeaveRequest, req.source_entity_id)
        if leave:
            return leave
    return db.execute(select(LeaveRequest).where(LeaveRequest.request_id == req.id)).scalars().first()


@hook("hr_leave")
def on_leave_workflow_finished(db, ctx, req, outcome: str) -> None:
    leave = _leave_for(db, req)
    if leave is None or leave.status != "pending":
        return
    status = {"completed": "approved", "rejected": "rejected"}.get(outcome, "cancelled")
    leave.status, leave.decided_by, leave.decided_at = status, ctx.uid, utcnow()
    new = {"status": status, "days": leave.days}
    if status == "approved":
        lt = db.get(LeaveType, leave.leave_type_id)
        b = get_balance(db, leave.employee_id, lt, leave.start_date.year, create=True)
        new["used_days_before"] = b.used_days or 0
        b.used_days = (b.used_days or 0) + leave.days
        new["used_days_after"] = b.used_days
    labels = {"approved": "اعتماد طلب الإجازة", "rejected": "رفض طلب الإجازة", "cancelled": "إلغاء طلب الإجازة"}
    signals.activity(db, "leave", leave.id, f"leave_{status}", labels[status], ctx.uid, request_id=req.id)
    owners = db.execute(select(User.id).where(User.employee_id == leave.employee_id)).scalars().all()
    signals.notify(db, owners, "hr.leave", labels[status], f"{leave.start_date} — {leave.end_date} ({leave.days:g} يوم)",
                   link="/hr/leaves", entity_type="leave", entity_id=leave.id, exclude=ctx.uid)
    signals.emit(db, f"hr.leave.{status}", {"leave_id": leave.id, "employee_id": leave.employee_id, "days": leave.days,
                                            "request_id": req.id})
    ctx.audit(f"hr.leave.{status}", "leave_request", leave.id, old={"status": "pending"}, new=new)
