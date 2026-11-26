"""Lightweight internal directory (names + units) for pickers. No sensitive data."""
from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy import or_, select

from ..core.context import Ctx, get_ctx
from ..models import Employee, OrgUnit, Position, User
from .common import like

router = APIRouter(prefix="/directory", tags=["directory"])


@router.get("/users")
def users(ctx: Ctx = Depends(get_ctx), q: str | None = None, unit_id: str | None = None, limit: int = 50):
    stmt = select(User, Employee).outerjoin(Employee, Employee.id == User.employee_id).where(
        User.status == "active", User.is_service_account.is_(False))
    if q:
        stmt = stmt.where(or_(User.display_name.ilike(like(q)), User.username.ilike(like(q))))
    if unit_id:
        stmt = stmt.where(Employee.primary_org_unit_id.in_(ctx.org.subtree(unit_id)))
    rows = ctx.db.execute(stmt.order_by(User.display_name).limit(min(limit, 200))).all()
    pos = {p.id: p.title_ar for p in ctx.db.execute(select(Position)).scalars()}
    return [{"id": u.id, "name": u.display_name, "username": u.username,
             "unit_id": e.primary_org_unit_id if e else None, "unit": ctx.org.name.get(e.primary_org_unit_id) if e else None,
             "position": pos.get(e.primary_position_id) if e else None} for u, e in rows]


@router.get("/units")
def units(ctx: Ctx = Depends(get_ctx)):
    rows = ctx.db.execute(select(OrgUnit).where(OrgUnit.status != "archived").order_by(OrgUnit.sort_order, OrgUnit.name_ar)).scalars()
    return [{"id": u.id, "name": u.name_ar, "code": u.code, "type": u.unit_type, "parent_id": u.parent_id, "status": u.status,
             "is_demo": u.is_demo} for u in rows]
