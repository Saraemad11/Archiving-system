"""Authority matrix evaluation (formal power, separate from system permissions)."""
from __future__ import annotations

from datetime import date

from sqlalchemy import or_, select

from ..core.context import Ctx, OrgTree
from ..models import Authority, EmployeePosition, User


def _code_matches(pattern: str, code: str) -> bool:
    return pattern == code or pattern == "*" or (pattern.endswith(".*") and code.startswith(pattern[:-1]))


def _active(a: Authority, today: date) -> bool:
    return a.status == "active" and (a.start_date is None or a.start_date <= today) and (a.end_date is None or a.end_date >= today)


def _covers(org: OrgTree, a: Authority, unit_id: str | None) -> bool:
    if a.scope_org_unit_id is None:
        return True
    if unit_id is None:
        return False
    return unit_id == a.scope_org_unit_id or (a.include_subunits and unit_id in org.subtree(a.scope_org_unit_id))


def _within_limits(a: Authority, conf_rank: int | None, amount: float | None) -> bool:
    lim = a.limits or {}
    if conf_rank is not None and lim.get("max_confidentiality_rank") is not None and conf_rank > int(lim["max_confidentiality_rank"]):
        return False
    if amount is not None and lim.get("max_amount") is not None and amount > float(lim["max_amount"]):
        return False
    return True


def find_authority(ctx: Ctx, action_code: str, unit_id: str | None = None, conf_rank: int | None = None,
                   amount: float | None = None) -> Authority | None:
    """Return the active Authority row that lets the caller perform `action_code`, or None."""
    if ctx.employee is None:
        return None
    today = date.today()
    conds = [Authority.employee_id == ctx.employee.id]
    if ctx.position_ids:
        conds.append(Authority.position_id.in_(ctx.position_ids))
    rows = ctx.db.execute(select(Authority).where(Authority.status == "active", or_(*conds))).scalars().all()
    for a in rows:
        if _active(a, today) and _code_matches(a.action_code, action_code) and _covers(ctx.org, a, unit_id) \
                and _within_limits(a, conf_rank, amount):
            return a
    return None


def holders(db, org: OrgTree, action_code: str, unit_id: str | None = None, conf_rank: int | None = None) -> list[str]:
    """User ids currently holding an authority for action_code over unit_id."""
    today = date.today()
    out: list[str] = []
    for a in db.execute(select(Authority).where(Authority.status == "active")).scalars():
        if not (_active(a, today) and _code_matches(a.action_code, action_code) and _covers(org, a, unit_id)
                and _within_limits(a, conf_rank, None)):
            continue
        emp_ids = []
        if a.employee_id:
            emp_ids.append(a.employee_id)
        if a.position_id:
            emp_ids += [ep.employee_id for ep in db.execute(select(EmployeePosition).where(
                EmployeePosition.position_id == a.position_id, EmployeePosition.start_date <= today,
                or_(EmployeePosition.end_date.is_(None), EmployeePosition.end_date >= today))).scalars()]
        if emp_ids:
            for u in db.execute(select(User.id).where(User.employee_id.in_(emp_ids), User.status == "active")).scalars():
                if u not in out:
                    out.append(u)
    return out
