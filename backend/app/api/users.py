"""User accounts, role assignments, sessions, roles and the permission builder.

Guard rails:
* nobody changes their own roles, status, clearance or employee link;
* protected roles (super admin) are assigned / removed only by a holder of
  roles.assign_protected with an MFA-enrolled, recently verified session, and the
  last active super admin can never be removed or deactivated;
* the same step-up applies to resetting / deactivating a protected account and to
  editing a protected role.
"""
from __future__ import annotations

import secrets
import string
from datetime import datetime

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select

from ..core import signals
from ..core.audit import security_event
from ..core.catalog import PERMISSION_CODES, PERMISSIONS
from ..core.context import Ctx, get_ctx, require_recent_mfa
from ..core.errors import AppError, Conflict, Forbidden, NotFound, Validation
from ..core.security import hash_password, password_policy_errors
from ..models import (ConfidentialityLevel, Employee, OrgUnit, Permission, Role, RolePermission, User, UserRole,
                      UserSession, utcnow)
from .common import Page, iso, like, unit_names, user_names

router = APIRouter(prefix="/users", tags=["users"])
roles_router = APIRouter(tags=["roles"])
routers = [roles_router]

CATEGORY_LABELS = {
    "users": "المستخدمون", "roles": "الأدوار والصلاحيات", "employees": "الموظفون", "organization": "الهيكل التنظيمي",
    "authority": "مصفوفة السلطات", "hr": "الموارد البشرية", "archive": "الأرشيف والمستندات", "letters": "الخطابات",
    "access": "إدارة الوصول", "requests": "الطلبات", "tasks": "المهام", "workflow": "مسارات العمل",
    "communications": "المراسلات الداخلية", "reports": "التقارير", "audit": "التدقيق والأمن", "settings": "إعدادات النظام",
}
EMAIL_RE = r"^[^@\s]+@[^@\s]+\.[^@\s]+$"
STATUS_ACTIONS = {"active": "activate", "inactive": "deactivate", "suspended": "suspend"}


# ------------------------------------------------------------------ helpers ---
def _active_assignment(now: datetime):
    return [or_(UserRole.valid_from.is_(None), UserRole.valid_from <= now),
            or_(UserRole.valid_until.is_(None), UserRole.valid_until > now)]


def _is_active(ur: UserRole, now: datetime) -> bool:
    return (ur.valid_from is None or ur.valid_from <= now) and (ur.valid_until is None or ur.valid_until > now)


def protected_holders(db, exclude_assignment: str | None = None) -> set[str]:
    """Active users currently holding an active protected-role assignment."""
    now = utcnow()
    q = select(UserRole.user_id).join(Role, Role.id == UserRole.role_id).join(User, User.id == UserRole.user_id).where(
        Role.is_protected.is_(True), User.status == "active", *_active_assignment(now))
    if exclude_assignment:
        q = q.where(UserRole.id != exclude_assignment)
    return set(db.execute(q).scalars())


def holds_protected(db, user_id: str) -> bool:
    now = utcnow()
    return db.execute(select(UserRole.id).join(Role, Role.id == UserRole.role_id).where(
        UserRole.user_id == user_id, Role.is_protected.is_(True), *_active_assignment(now))).first() is not None


def strict_step_up(ctx: Ctx) -> None:
    """Protected changes always need an enrolled second factor and a recent verification,
    even where MFA enforcement is switched off for ordinary logins."""
    if ctx.api_client is not None:
        raise Forbidden("لا يمكن تنفيذ هذا الإجراء عبر مفاتيح التكامل", "interactive_session_required")
    if not ctx.user.mfa_enabled:
        ctx.deny("step_up:mfa_not_enrolled", "user", ctx.uid)
        raise Forbidden("هذا الإجراء يتطلب تفعيل التحقق بخطوتين لحسابك", "mfa_enrollment_required")
    require_recent_mfa(ctx)


def require_protected(ctx: Ctx) -> None:
    ctx.require("roles.assign_protected")
    strict_step_up(ctx)


def require_global(ctx: Ctx, perm: str, target_type: str | None = None, target_id: str | None = None) -> None:
    if ctx.units_for(perm) is not None:
        ctx.deny(f"perm:{perm}", target_type, target_id)
        raise Forbidden(details={"permission": perm})


def _get_user(ctx: Ctx, uid: str) -> User:
    u = ctx.db.get(User, uid)
    if not u:
        raise NotFound()
    return u


def _not_self(ctx: Ctx, u: User, msg: str, code: str = "self_action") -> None:
    if u.id == ctx.uid:
        ctx.deny(f"self:{code}", "user", u.id)
        raise Forbidden(msg, code)


def _revoke_sessions(db, user_id: str, reason: str) -> int:
    n = 0
    for s in db.execute(select(UserSession).where(UserSession.user_id == user_id, UserSession.revoked_at.is_(None))).scalars():
        s.revoked_at, s.revoked_reason = utcnow(), reason
        n += 1
    return n


def temp_password(username: str = "") -> str:
    alphabet = string.ascii_letters + string.digits
    while True:
        pw = "".join(secrets.choice(alphabet) for _ in range(14)) + secrets.choice("!@#$%&*?") + secrets.choice(string.digits)
        if not password_policy_errors(pw, username):
            return pw


def assignments_out(db, items: list[UserRole]) -> list[dict]:
    roles = {r.id: r for r in db.execute(select(Role).where(Role.id.in_({i.role_id for i in items}))).scalars()} if items else {}
    units = unit_names(db, [i.scope_org_unit_id for i in items])
    users = user_names(db, [i.assigned_by for i in items])
    now = utcnow()
    out = []
    for i in items:
        r = roles.get(i.role_id)
        out.append({"id": i.id, "user_id": i.user_id, "role_id": i.role_id, "role_code": r.code if r else None,
                    "role_name": r.name_ar if r else None, "is_protected": bool(r and r.is_protected), "scope": i.scope,
                    "scope_org_unit_id": i.scope_org_unit_id, "scope_unit_name": units.get(i.scope_org_unit_id),
                    "include_subunits": i.include_subunits, "valid_from": iso(i.valid_from), "valid_until": iso(i.valid_until),
                    "assigned_by": users.get(i.assigned_by), "reason": i.reason, "created_at": iso(i.created_at),
                    "active": _is_active(i, now)})
    return out


USER_FIELDS = ("id", "username", "email", "display_name", "status", "status_reason", "must_change_password",
               "password_changed_at", "last_login_at", "last_activity_at", "mfa_enabled", "mfa_enrolled_at",
               "clearance_level_id", "employee_id", "preferred_lang", "is_service_account", "is_demo", "created_at", "updated_at")


def users_out(db, items: list[User]) -> list[dict]:
    """Never exposes password_hash / mfa_secret_enc."""
    ids = [u.id for u in items]
    assigns = db.execute(select(UserRole).where(UserRole.user_id.in_(ids))).scalars().all() if ids else []
    by_user: dict[str, list[dict]] = {}
    for a in assignments_out(db, assigns):
        by_user.setdefault(a["user_id"], []).append(a)
    emp_rows = db.execute(select(Employee.id, Employee.full_name_ar, Employee.primary_org_unit_id).where(
        Employee.id.in_([u.employee_id for u in items if u.employee_id]))).all() if items else []
    emps = {e[0]: e[1] for e in emp_rows}
    emp_unit = {e[0]: e[2] for e in emp_rows}
    from ..models import OrgUnit
    unit_name = dict(db.execute(select(OrgUnit.id, OrgUnit.name_ar).where(OrgUnit.id.in_({x for x in emp_unit.values() if x}))).all()) if emp_unit else {}
    levels = {lv.id: lv for lv in db.execute(select(ConfidentialityLevel)).scalars()}
    now = utcnow()
    out = []
    for u in items:
        d = {k: iso(getattr(u, k)) for k in USER_FIELDS}
        lv = levels.get(u.clearance_level_id)
        uid_unit = emp_unit.get(u.employee_id)
        d.update(employee_name=emps.get(u.employee_id), unit_id=uid_unit, unit_name=unit_name.get(uid_unit),
                 clearance_name=lv.name_ar if lv else None,
                 locked=bool(u.locked_until and u.locked_until > now), roles=by_user.get(u.id, []))
        out.append(d)
    return out


# -------------------------------------------------------------------- users ---
@router.get("")
def list_users(ctx: Ctx = Depends(get_ctx), page: Page = Depends(), q: str | None = None, status: str | None = None,
               role: str | None = None, sort: str = "username"):
    ctx.require("users.view")
    stmt = select(User)
    if q:
        pat = like(q)
        stmt = stmt.where(or_(User.username.ilike(pat), User.display_name.ilike(pat), User.email.ilike(pat)))
    if status:
        stmt = stmt.where(User.status == status)
    if role:
        stmt = stmt.where(User.id.in_(select(UserRole.user_id).join(Role, Role.id == UserRole.role_id).where(
            or_(Role.code == role, Role.id == role), *_active_assignment(utcnow()))))
    order = {"username": User.username.asc(), "-last_activity": User.last_activity_at.desc(), "-last_login": User.last_login_at.desc(),
             "-created_at": User.created_at.desc(), "display_name": User.display_name.asc()}.get(sort, User.username.asc())
    rows_, total = page.apply(ctx.db, stmt.order_by(order))
    return page.wrap(users_out(ctx.db, [r[0] for r in rows_]), total)


@router.get("/{uid}")
def get_user(uid: str, ctx: Ctx = Depends(get_ctx)):
    ctx.require("users.view")
    u = _get_user(ctx, uid)
    out = users_out(ctx.db, [u])[0]
    out["active_sessions"] = ctx.db.execute(select(func.count()).where(
        UserSession.user_id == u.id, UserSession.revoked_at.is_(None), UserSession.expires_at > utcnow())).scalar() or 0
    return out


class UserIn(BaseModel):
    username: str = Field(min_length=3, max_length=64, pattern=r"^[A-Za-z0-9._\-]+$")
    display_name: str = Field(min_length=2, max_length=190)
    email: str | None = Field(default=None, max_length=190, pattern=EMAIL_RE)
    password: str | None = Field(default=None, max_length=256)
    employee_id: str | None = None
    clearance_level_id: str | None = None
    preferred_lang: str = Field(default="ar", pattern="^(ar|en)$")
    status: str = Field(default="active", pattern="^(active|pending)$")
    # one record per person: when no existing employee is linked, the employee file is created here, in this department
    org_unit_id: str | None = None
    position_id: str | None = None
    phone: str | None = Field(default=None, max_length=40)


class UserUpdate(BaseModel):
    display_name: str | None = Field(default=None, min_length=2, max_length=190)
    email: str | None = Field(default=None, max_length=190, pattern=EMAIL_RE)
    preferred_lang: str | None = Field(default=None, pattern="^(ar|en)$")
    clearance_level_id: str | None = None


def _check_employee_link(db, employee_id: str | None, user_id: str | None = None) -> None:
    if not employee_id:
        return
    if not db.get(Employee, employee_id):
        raise Validation("الموظف غير موجود")
    q = select(User.id).where(User.employee_id == employee_id)
    if user_id:
        q = q.where(User.id != user_id)
    if db.execute(q).first():
        raise Conflict("هذا الموظف مرتبط بحساب مستخدم آخر")


@router.post("")
def create_user(body: UserIn, ctx: Ctx = Depends(get_ctx)):
    ctx.require("users.create")
    db = ctx.db
    username = body.username.strip().lower()
    if db.execute(select(User.id).where(User.username == username)).first():
        raise Conflict("اسم المستخدم مستخدم بالفعل")
    if body.email and db.execute(select(User.id).where(User.email == body.email.lower())).first():
        raise Conflict("البريد الإلكتروني مستخدم بالفعل")
    _check_employee_link(db, body.employee_id)
    if body.clearance_level_id and not db.get(ConfidentialityLevel, body.clearance_level_id):
        raise Validation("درجة التصريح غير موجودة")
    generated = None
    if body.password:
        errs = password_policy_errors(body.password, username)
        if errs:
            raise Validation("كلمة المرور لا تستوفي سياسة الأمان", errs)
        password = body.password
    else:
        password = generated = temp_password(username)
    u = User(username=username, display_name=body.display_name.strip(), email=body.email.lower() if body.email else None,
             password_hash=hash_password(password), status=body.status, must_change_password=True,
             employee_id=body.employee_id, clearance_level_id=body.clearance_level_id, preferred_lang=body.preferred_lang,
             created_by=ctx.uid)
    db.add(u)
    db.flush()
    if not body.employee_id and body.org_unit_id:
        u.employee_id = _create_employee_for(ctx, u, body)
    signals.emit(db, "user.created", {"user_id": u.id, "username": u.username})
    ctx.audit("user.create", "user", u.id, new={"username": u.username, "display_name": u.display_name, "email": u.email,
                                                "employee_id": u.employee_id, "status": u.status,
                                                "clearance_level_id": u.clearance_level_id})
    ctx.commit()
    out = users_out(db, [u])[0]
    if generated:
        out["temporary_password"] = generated  # shown once, never stored in clear
    return out


def _create_employee_for(ctx: Ctx, u: User, body: UserIn) -> str:
    """The person's employee file (department, position) — the HR record, the org chart and the account stay one person."""
    from datetime import date as _date
    from ..core.numbering import next_number
    from ..models import Employee, EmployeeHistory, EmployeePosition, OrgUnit, Position
    from .org import require_in_scope
    db = ctx.db
    if not db.get(OrgUnit, body.org_unit_id):
        raise Validation("الإدارة غير موجودة")
    pos = db.get(Position, body.position_id) if body.position_id else None
    if body.position_id and not pos:
        raise Validation("المنصب غير موجود")
    require_in_scope(ctx, "employees.create", body.org_unit_id, "employee", None)
    from sqlalchemy import select as _select
    no = next_number(db, "EMP")
    while db.execute(_select(Employee.id).where(Employee.employee_no == no)).first():
        no = next_number(db, "EMP")
    emp = Employee(employee_no=no, full_name_ar=u.display_name, email=u.email, phone=body.phone,
                   primary_org_unit_id=body.org_unit_id, primary_position_id=pos.id if pos else None,
                   hire_date=_date.today(), employment_status="active", created_by=ctx.uid)
    db.add(emp)
    db.flush()
    if pos:
        db.add(EmployeePosition(employee_id=emp.id, position_id=pos.id, org_unit_id=body.org_unit_id, start_date=emp.hire_date,
                                created_by=ctx.uid, source_ref="إنشاء الحساب"))
    db.add(EmployeeHistory(employee_id=emp.id, event_type="hire", title="تسجيل الموظف مع إنشاء الحساب", effective_date=emp.hire_date,
                           details={"unit_id": body.org_unit_id, "position_id": body.position_id}, recorded_by=ctx.uid))
    ctx.audit("employee.create", "employee", emp.id, new={"employee_no": emp.employee_no, "unit": body.org_unit_id, "via": "user.create"})
    return emp.id


@router.put("/{uid}")
def update_user(uid: str, body: UserUpdate, ctx: Ctx = Depends(get_ctx)):
    ctx.require("users.edit")
    db = ctx.db
    u = _get_user(ctx, uid)
    data = body.model_dump(exclude_unset=True)
    if "email" in data and data["email"]:
        data["email"] = data["email"].lower()
    changes = {k: v for k, v in data.items() if getattr(u, k) != v}
    if not changes:
        raise Validation("لا توجد تغييرات")
    if "clearance_level_id" in changes:
        _not_self(ctx, u, "لا يمكنك تغيير درجة التصريح الأمني لحسابك")
        if changes["clearance_level_id"] and not db.get(ConfidentialityLevel, changes["clearance_level_id"]):
            raise Validation("درجة التصريح غير موجودة")
        if holds_protected(db, u.id):
            require_protected(ctx)
    if changes.get("email") and db.execute(select(User.id).where(User.email == changes["email"], User.id != u.id)).first():
        raise Conflict("البريد الإلكتروني مستخدم بالفعل")
    old = {k: getattr(u, k) for k in changes}
    for k, v in changes.items():
        setattr(u, k, v)
    ctx.audit("user.update", "user", u.id, old=old, new=changes)
    ctx.commit()
    return users_out(db, [u])[0]


class LinkEmployeeIn(BaseModel):
    employee_id: str | None = None
    reason: str | None = Field(default=None, max_length=2000)


@router.post("/{uid}/employee")
def link_employee(uid: str, body: LinkEmployeeIn, ctx: Ctx = Depends(get_ctx)):
    ctx.require("users.edit")
    u = _get_user(ctx, uid)
    _not_self(ctx, u, "لا يمكنك تغيير ربط حسابك بسجل الموظف")
    if u.employee_id == body.employee_id:
        raise Validation("لا توجد تغييرات")
    _check_employee_link(ctx.db, body.employee_id, u.id)
    old = u.employee_id
    u.employee_id = body.employee_id
    ctx.audit("user.link_employee", "user", u.id, old={"employee_id": old}, new={"employee_id": body.employee_id}, reason=body.reason)
    ctx.commit()
    return users_out(ctx.db, [u])[0]


class StatusIn(BaseModel):
    status: str = Field(pattern="^(active|inactive|suspended)$")
    reason: str = Field(min_length=3, max_length=2000)


def change_status(ctx: Ctx, u: User, status: str, reason: str, events: list) -> None:
    """All checks run before any mutation, so a failure leaves nothing half-done (used by bulk actions)."""
    db = ctx.db
    ctx.require("users.deactivate", None, "user", u.id)
    _not_self(ctx, u, "لا يمكنك تغيير حالة حسابك بنفسك")
    if status not in ("active", "inactive", "suspended"):
        raise Validation("الحالة غير صالحة")
    if u.status == status:
        raise Conflict("الحساب في هذه الحالة بالفعل", "no_change")
    protected = holds_protected(db, u.id)
    if protected:
        require_protected(ctx)
        if status != "active" and not (protected_holders(db) - {u.id}):
            raise Conflict("لا يمكن تعطيل آخر مدير نظام أعلى نشط", "last_super_admin")
    old = u.status
    u.status, u.status_reason = status, reason
    revoked = 0
    if status == "active":
        u.failed_logins, u.locked_until = 0, None
    else:
        revoked = _revoke_sessions(db, u.id, f"account_{status}")
    ctx.audit(f"user.{STATUS_ACTIONS[status]}", "user", u.id,
              old={"status": old}, new={"status": status, "sessions_revoked": revoked}, reason=reason)
    if protected:
        events.append(("protected_account_status", {"target_user_id": u.id, "status": status}))


def _flush_events(ctx: Ctx, events: list) -> None:
    for kind, details in events:
        security_event(kind, "critical", user_id=ctx.uid, ip=ctx.ip, **details)


@router.post("/{uid}/status")
def set_status(uid: str, body: StatusIn, ctx: Ctx = Depends(get_ctx)):
    u = _get_user(ctx, uid)
    events: list = []
    change_status(ctx, u, body.status, body.reason, events)
    ctx.commit()
    _flush_events(ctx, events)
    return users_out(ctx.db, [u])[0]


class ResetIn(BaseModel):
    reason: str | None = Field(default=None, max_length=2000)


@router.post("/{uid}/reset-password")
def reset_password(uid: str, body: ResetIn, ctx: Ctx = Depends(get_ctx)):
    ctx.require("users.reset_password")
    u = _get_user(ctx, uid)
    _not_self(ctx, u, "استخدم تغيير كلمة المرور لحسابك بدلًا من إعادة التعيين")
    events: list = []
    if holds_protected(ctx.db, u.id):
        require_protected(ctx)
        events.append(("protected_account_password_reset", {"target_user_id": u.id}))
    pw = temp_password(u.username)
    u.password_hash, u.must_change_password, u.password_changed_at = hash_password(pw), True, utcnow()
    u.failed_logins, u.locked_until = 0, None
    n = _revoke_sessions(ctx.db, u.id, "password_reset")
    ctx.audit("user.reset_password", "user", u.id, new={"sessions_revoked": n, "must_change_password": True}, reason=body.reason)
    ctx.commit()
    _flush_events(ctx, events)
    return {"ok": True, "temporary_password": pw, "must_change_password": True, "sessions_revoked": n}


# ----------------------------------------------------------------- sessions ---
@router.get("/{uid}/sessions")
def user_sessions(uid: str, ctx: Ctx = Depends(get_ctx), include_ended: bool = False):
    ctx.require("users.manage_sessions")
    u = _get_user(ctx, uid)
    stmt = select(UserSession).where(UserSession.user_id == u.id).order_by(UserSession.created_at.desc())
    if not include_ended:
        stmt = stmt.where(UserSession.revoked_at.is_(None), UserSession.expires_at > utcnow())
    return [{"id": s.id, "ip": s.ip, "user_agent": s.user_agent, "created_at": iso(s.created_at), "last_seen_at": iso(s.last_seen_at),
             "expires_at": iso(s.expires_at), "revoked_at": iso(s.revoked_at), "revoked_reason": s.revoked_reason,
             "mfa_verified_at": iso(s.mfa_verified_at), "current": bool(ctx.session and s.id == ctx.session.id)}
            for s in ctx.db.execute(stmt.limit(200)).scalars()]


@router.post("/{uid}/sessions/{sid}/revoke")
def revoke_user_session(uid: str, sid: str, ctx: Ctx = Depends(get_ctx)):
    ctx.require("users.manage_sessions")
    s = ctx.db.get(UserSession, sid)
    if not s or s.user_id != uid:
        raise NotFound()
    if s.revoked_at:
        raise Conflict("الجلسة منتهية بالفعل")
    s.revoked_at, s.revoked_reason = utcnow(), "admin_revoked"
    ctx.audit("user.session_revoke", "session", sid, new={"user_id": uid})
    ctx.commit()
    return {"ok": True}


@router.post("/{uid}/sessions/revoke-all")
def revoke_all_sessions(uid: str, body: ResetIn, ctx: Ctx = Depends(get_ctx)):
    ctx.require("users.manage_sessions")
    u = _get_user(ctx, uid)
    n = _revoke_sessions(ctx.db, u.id, "admin_revoked")
    ctx.audit("user.sessions_revoke_all", "user", u.id, new={"sessions_revoked": n}, reason=body.reason)
    ctx.commit()
    return {"ok": True, "sessions_revoked": n}


# ------------------------------------------------------------ role assignment -
class AssignRoleIn(BaseModel):
    role_id: str
    scope: str = Field(default="global", pattern="^(global|department)$")
    scope_org_unit_id: str | None = None
    include_subunits: bool = True
    valid_from: datetime | None = None
    valid_until: datetime | None = None
    reason: str = Field(min_length=3, max_length=2000)


def assign_role(ctx: Ctx, u: User, body: AssignRoleIn, events: list) -> UserRole:
    db = ctx.db
    _not_self(ctx, u, "لا يمكنك تعديل أدوارك بنفسك", "self_role_change")
    role = db.get(Role, body.role_id)
    if not role:
        raise NotFound("الدور غير موجود")
    unit = body.scope_org_unit_id if body.scope == "department" else None
    if body.scope == "department":
        if not unit:
            raise Validation("حدد الإدارة لنطاق الدور")
        if not db.get(OrgUnit, unit):
            raise Validation("الإدارة غير موجودة")
        ctx.require("users.assign_roles", unit, "user", u.id)
    else:
        ctx.require("users.assign_roles", None, "user", u.id)
        require_global(ctx, "users.assign_roles", "user", u.id)
    now = utcnow()
    if body.valid_until and body.valid_until <= now:
        raise Validation("تاريخ انتهاء الدور يجب أن يكون في المستقبل")
    if body.valid_from and body.valid_until and body.valid_until <= body.valid_from:
        raise Validation("تاريخ الانتهاء يسبق تاريخ البدء")
    if role.is_protected:
        if body.scope != "global":
            raise Validation("الأدوار المحمية تُسند على مستوى المؤسسة فقط")
        require_protected(ctx)
    existing = db.execute(select(UserRole).where(UserRole.user_id == u.id, UserRole.role_id == role.id,
                                                 UserRole.scope_org_unit_id.is_(None) if unit is None else UserRole.scope_org_unit_id == unit)
                          ).scalars().first()
    if existing and _is_active(existing, now):
        raise Conflict("الدور مسند للمستخدم بالفعل بنفس النطاق")
    ur = existing or UserRole(user_id=u.id, role_id=role.id, scope_org_unit_id=unit)
    old = assignments_out(db, [existing])[0] if existing else None
    ur.scope, ur.include_subunits, ur.valid_from, ur.valid_until = body.scope, body.include_subunits, body.valid_from, body.valid_until
    ur.assigned_by, ur.reason = ctx.uid, body.reason
    if existing is None:
        db.add(ur)
    db.flush()
    signals.notify(db, [u.id], "security.alert", f"تم إسناد الدور «{role.name_ar}» لحسابك", body.reason, link="/account")
    ctx.audit("user.role_assign", "user", u.id, old=old,
              new={"assignment": ur.id, "role": role.code, "scope": ur.scope, "unit": unit, "valid_until": iso(ur.valid_until)},
              reason=body.reason)
    if role.is_protected:
        events.append(("protected_role_change", {"action": "assign", "target_user_id": u.id, "role": role.code}))
    return ur


def remove_role(ctx: Ctx, u: User, ur: UserRole, reason: str, events: list) -> None:
    db = ctx.db
    _not_self(ctx, u, "لا يمكنك تعديل أدوارك بنفسك", "self_role_change")
    role = db.get(Role, ur.role_id)
    if ur.scope == "department" and ur.scope_org_unit_id:
        ctx.require("users.assign_roles", ur.scope_org_unit_id, "user", u.id)
    else:
        require_global(ctx, "users.assign_roles", "user", u.id)
    now = utcnow()
    if not _is_active(ur, now):
        raise Conflict("الإسناد منتهٍ بالفعل")
    if role and role.is_protected:
        require_protected(ctx)
        if not protected_holders(db, exclude_assignment=ur.id):
            raise Conflict("لا يمكن سحب الدور من آخر مدير نظام أعلى نشط", "last_super_admin")
    old = assignments_out(db, [ur])[0]
    ur.valid_until = now  # ended, kept for history
    signals.notify(db, [u.id], "security.alert", f"تم سحب الدور «{role.name_ar if role else ''}» من حسابك", reason, link="/account")
    ctx.audit("user.role_remove", "user", u.id, old=old, new={"assignment": ur.id, "valid_until": iso(now)}, reason=reason)
    if role and role.is_protected:
        events.append(("protected_role_change", {"action": "remove", "target_user_id": u.id, "role": role.code}))


@router.get("/{uid}/roles")
def user_roles(uid: str, ctx: Ctx = Depends(get_ctx), include_ended: bool = False):
    ctx.require("users.view")
    u = _get_user(ctx, uid)
    items = assignments_out(ctx.db, ctx.db.execute(select(UserRole).where(UserRole.user_id == u.id)
                                                   .order_by(UserRole.created_at.desc())).scalars().all())
    return items if include_ended else [i for i in items if i["active"]]


@router.post("/{uid}/roles")
def add_user_role(uid: str, body: AssignRoleIn, ctx: Ctx = Depends(get_ctx)):
    u = _get_user(ctx, uid)
    events: list = []
    ur = assign_role(ctx, u, body, events)
    ctx.commit()
    _flush_events(ctx, events)
    return assignments_out(ctx.db, [ur])[0]


class RemoveRoleIn(BaseModel):
    reason: str = Field(min_length=3, max_length=2000)


@router.post("/{uid}/roles/{aid}/revoke")
def revoke_user_role(uid: str, aid: str, body: RemoveRoleIn, ctx: Ctx = Depends(get_ctx)):
    u = _get_user(ctx, uid)
    ur = ctx.db.get(UserRole, aid)
    if not ur or ur.user_id != u.id:
        raise NotFound()
    events: list = []
    remove_role(ctx, u, ur, body.reason, events)
    ctx.commit()
    _flush_events(ctx, events)
    return {"ok": True}


# --------------------------------------------------------------------- bulk ---
class BulkIn(BaseModel):
    user_ids: list[str] = Field(min_length=1, max_length=500)
    action: str = Field(pattern="^(activate|deactivate|suspend|assign_role)$")
    reason: str = Field(min_length=3, max_length=2000)
    role_id: str | None = None
    scope: str = Field(default="global", pattern="^(global|department)$")
    scope_org_unit_id: str | None = None
    include_subunits: bool = True
    valid_until: datetime | None = None


@router.post("/bulk")
def bulk_action(body: BulkIn, ctx: Ctx = Depends(get_ctx)):
    """Each user is checked and processed individually (own commit per id); the response reports the outcome per id."""
    if body.action == "assign_role" and not body.role_id:
        raise Validation("حدد الدور المراد إسناده")
    results = []
    status = {"activate": "active", "deactivate": "inactive", "suspend": "suspended"}.get(body.action)
    for uid in dict.fromkeys(body.user_ids):
        events: list = []
        try:
            u = ctx.db.get(User, uid)
            if not u:
                raise NotFound("المستخدم غير موجود")
            if status:
                change_status(ctx, u, status, body.reason, events)
            else:
                assign_role(ctx, u, AssignRoleIn(role_id=body.role_id, scope=body.scope, scope_org_unit_id=body.scope_org_unit_id,
                                                 include_subunits=body.include_subunits, valid_until=body.valid_until,
                                                 reason=body.reason), events)
            ctx.commit()
            _flush_events(ctx, events)
            results.append({"id": uid, "ok": True})
        except AppError as e:
            ctx.db.rollback()  # nothing of a failed item survives (checks run before mutations anyway)
            ctx._pending_audit.clear()
            results.append({"id": uid, "ok": False, "error": {"code": e.code, "message": e.message}})
    return {"action": body.action, "succeeded": sum(1 for r in results if r["ok"]),
            "failed": sum(1 for r in results if not r["ok"]), "results": results}


# -------------------------------------------------------------------- roles ---
def roles_out(db, items: list[Role]) -> list[dict]:
    ids = [r.id for r in items]
    perm_c = dict(db.execute(select(RolePermission.role_id, func.count()).where(RolePermission.role_id.in_(ids))
                             .group_by(RolePermission.role_id)).all()) if ids else {}
    user_c = dict(db.execute(select(UserRole.role_id, func.count(func.distinct(UserRole.user_id))).where(
        UserRole.role_id.in_(ids), *_active_assignment(utcnow())).group_by(UserRole.role_id)).all()) if ids else {}
    return [{"id": r.id, "code": r.code, "name_ar": r.name_ar, "name_en": r.name_en, "description": r.description,
             "is_system": r.is_system, "is_protected": r.is_protected, "requires_mfa": r.requires_mfa,
             "permission_count": perm_c.get(r.id, 0), "user_count": user_c.get(r.id, 0),
             "created_at": iso(r.created_at), "updated_at": iso(r.updated_at)} for r in items]


def _role_perms(db, role_id: str) -> list[str]:
    return sorted(db.execute(select(RolePermission.permission_code).where(RolePermission.role_id == role_id)).scalars())


def _validate_codes(codes: list[str]) -> list[str]:
    bad = sorted({c for c in codes if c not in PERMISSION_CODES})
    if bad:
        raise Validation("صلاحيات غير معروفة", {"invalid": bad})
    return sorted(set(codes))


@roles_router.get("/roles")
def list_roles(ctx: Ctx = Depends(get_ctx)):
    ctx.require("roles.view")
    return roles_out(ctx.db, ctx.db.execute(select(Role).order_by(Role.is_system.desc(), Role.name_ar)).scalars().all())


@roles_router.get("/roles/{rid}")
def get_role(rid: str, ctx: Ctx = Depends(get_ctx)):
    ctx.require("roles.view")
    db = ctx.db
    r = db.get(Role, rid)
    if not r:
        raise NotFound()
    assigns = db.execute(select(UserRole).where(UserRole.role_id == r.id, *_active_assignment(utcnow()))).scalars().all()
    names = user_names(db, [a.user_id for a in assigns])
    return {**roles_out(db, [r])[0], "permissions": _role_perms(db, r.id),
            "assignments": [{**a, "user_name": names.get(a["user_id"])} for a in assignments_out(db, assigns)]}


class RoleIn(BaseModel):
    code: str = Field(min_length=3, max_length=64, pattern=r"^[a-z][a-z0-9_]+$")
    name_ar: str = Field(min_length=2, max_length=190)
    name_en: str = Field(min_length=2, max_length=190)
    description: str | None = None
    requires_mfa: bool = False
    permissions: list[str] = []


class RoleUpdate(BaseModel):
    name_ar: str | None = Field(default=None, min_length=2, max_length=190)
    name_en: str | None = Field(default=None, min_length=2, max_length=190)
    description: str | None = None
    requires_mfa: bool | None = None


class RolePermsIn(BaseModel):
    permissions: list[str]
    reason: str | None = Field(default=None, max_length=2000)


@roles_router.post("/roles")
def create_role(body: RoleIn, ctx: Ctx = Depends(get_ctx)):
    ctx.require("roles.manage")
    db = ctx.db
    if db.execute(select(Role.id).where(Role.code == body.code)).first():
        raise Conflict("رمز الدور مستخدم")
    codes = _validate_codes(body.permissions)
    r = Role(code=body.code, name_ar=body.name_ar, name_en=body.name_en, description=body.description,
             requires_mfa=body.requires_mfa, is_system=False, is_protected=False)
    db.add(r)
    db.flush()
    db.add_all([RolePermission(role_id=r.id, permission_code=c) for c in codes])
    ctx.audit("role.create", "role", r.id, new={**body.model_dump(exclude={"permissions"}), "permissions": codes})
    ctx.commit()
    return {**roles_out(db, [r])[0], "permissions": codes}


@roles_router.put("/roles/{rid}")
def update_role(rid: str, body: RoleUpdate, ctx: Ctx = Depends(get_ctx)):
    ctx.require("roles.manage")
    r = ctx.db.get(Role, rid)
    if not r:
        raise NotFound()
    changes = {k: v for k, v in body.model_dump(exclude_unset=True).items() if getattr(r, k) != v}
    if not changes:
        raise Validation("لا توجد تغييرات")
    if r.is_protected:
        strict_step_up(ctx)
    old = {k: getattr(r, k) for k in changes}
    for k, v in changes.items():
        setattr(r, k, v)
    ctx.audit("role.update", "role", r.id, old=old, new=changes)
    ctx.commit()
    return roles_out(ctx.db, [r])[0]


@roles_router.put("/roles/{rid}/permissions")
def set_role_permissions(rid: str, body: RolePermsIn, ctx: Ctx = Depends(get_ctx)):
    """Full replacement from the permission builder (select-all / deselect-all happen client side)."""
    ctx.require("roles.manage")
    db = ctx.db
    r = db.get(Role, rid)
    if not r:
        raise NotFound()
    codes = _validate_codes(body.permissions)
    before = _role_perms(db, r.id)
    added, removed = sorted(set(codes) - set(before)), sorted(set(before) - set(codes))
    if not added and not removed:
        raise Validation("لا توجد تغييرات")
    if r.is_protected:
        strict_step_up(ctx)
    if added and r.id in ctx.role_ids:
        ctx.deny("self_escalation", "role", r.id)
        raise Forbidden("لا يمكنك إضافة صلاحيات إلى دور مسند إليك", "self_escalation")
    for rp in db.execute(select(RolePermission).where(RolePermission.role_id == r.id)).scalars():
        db.delete(rp)
    db.flush()
    db.add_all([RolePermission(role_id=r.id, permission_code=c) for c in codes])
    r.updated_at = utcnow()
    ctx.audit("role.permissions", "role", r.id, old={"permissions": before},
              new={"permissions": codes, "added": added, "removed": removed}, reason=body.reason)
    ctx.commit()
    if r.is_protected:
        security_event("protected_role_change", "critical", user_id=ctx.uid, ip=ctx.ip, action="permissions", role=r.code,
                       added=added, removed=removed)
    return {**roles_out(db, [r])[0], "permissions": codes, "added": added, "removed": removed}


@roles_router.delete("/roles/{rid}")
def delete_role(rid: str, ctx: Ctx = Depends(get_ctx)):
    ctx.require("roles.manage")
    db = ctx.db
    r = db.get(Role, rid)
    if not r:
        raise NotFound()
    if r.is_system or r.is_protected:
        raise Conflict("لا يمكن حذف الأدوار الأساسية للنظام", "system_role")
    if db.execute(select(UserRole.id).where(UserRole.role_id == r.id, *_active_assignment(utcnow()))).first():
        raise Conflict("لا يمكن حذف دور مسند لمستخدمين؛ اسحبه منهم أولًا", "role_in_use")
    old = {"code": r.code, "name_ar": r.name_ar, "permissions": _role_perms(db, r.id)}
    for model in (RolePermission, UserRole):  # ended assignments stay in the audit log
        for x in db.execute(select(model).where(model.role_id == r.id)).scalars():
            db.delete(x)
    db.flush()
    db.delete(r)
    ctx.audit("role.delete", "role", rid, old=old)
    ctx.commit()
    return {"ok": True}


@roles_router.get("/permissions")
def permission_catalog(ctx: Ctx = Depends(get_ctx)):
    """Grouped by category, in catalogue order (the permission builder)."""
    ctx.require("roles.view")
    rows_ = {p.code: p for p in ctx.db.execute(select(Permission)).scalars()}
    groups: dict[str, dict] = {}
    for code, cat, ar, en, sens in PERMISSIONS:
        p = rows_.get(code)
        g = groups.setdefault(cat, {"category": cat, "label": CATEGORY_LABELS.get(cat, cat), "permissions": []})
        g["permissions"].append({"code": code, "name_ar": p.name_ar if p else ar, "name_en": p.name_en if p else en,
                                 "description": p.description if p else None, "is_sensitive": p.is_sensitive if p else sens})
    return list(groups.values())
