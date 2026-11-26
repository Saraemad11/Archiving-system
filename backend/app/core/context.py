"""Per-request security context: who is calling, what they may do, and where.

All authorisation is decided here (backend), never in the browser. Role
assignments may be global or limited to an org unit (and its subunits); `can()`
and `units_for()` resolve that scope. Audit entries are queued on the context and
flushed after the business transaction commits; denials are written immediately.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

from fastapi import Depends, Request
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from ..config import settings
from ..db import get_db
from ..models import (ApiClient, ConfidentialityLevel, Employee, EmployeePosition, OrgUnit, Role, RolePermission,
                      User, UserRole, UserSession, utcnow)
from . import audit as audit_mod
from .crypto import sha256_hex
from .errors import Forbidden, Unauthorized

SESSION_COOKIE = "eims_session"


class OrgTree:
    def __init__(self, db: Session):
        rows = db.execute(select(OrgUnit.id, OrgUnit.parent_id, OrgUnit.name_ar, OrgUnit.manager_employee_id)).all()
        self.parent = {r.id: r.parent_id for r in rows}
        self.name = {r.id: r.name_ar for r in rows}
        self.manager = {r.id: r.manager_employee_id for r in rows}
        self.children: dict[str, list[str]] = {}
        for r in rows:
            if r.parent_id:
                self.children.setdefault(r.parent_id, []).append(r.id)

    def subtree(self, unit_id: str | None) -> set[str]:
        if not unit_id:
            return set()
        out, stack = set(), [unit_id]
        while stack:
            u = stack.pop()
            if u in out:
                continue
            out.add(u)
            stack.extend(self.children.get(u, []))
        return out

    def ancestors(self, unit_id: str | None) -> list[str]:
        out, seen = [], set()
        cur = self.parent.get(unit_id) if unit_id else None
        while cur and cur not in seen:
            out.append(cur)
            seen.add(cur)
            cur = self.parent.get(cur)
        return out


@dataclass
class Ctx:
    db: Session
    user: User | None = None
    session: UserSession | None = None
    api_client: ApiClient | None = None
    ip: str | None = None
    user_agent: str | None = None
    role_codes: set = field(default_factory=set)
    role_ids: set = field(default_factory=set)
    grants: dict = field(default_factory=dict)  # perm code -> list[(scope, unit_id, include_sub)]
    employee: Employee | None = None
    own_unit_ids: set = field(default_factory=set)
    position_ids: set = field(default_factory=set)
    clearance_rank: int = 2
    full_access: bool = False  # Super Admin policy: all data and functions, except formal approval
    _org: OrgTree | None = None
    _pending_audit: list = field(default_factory=list)
    _deny_queue: list = field(default_factory=list)

    # ------------------------------------------------------------ helpers ---
    @property
    def uid(self) -> str | None:
        return self.user.id if self.user else None

    @property
    def org(self) -> OrgTree:
        if self._org is None:
            self._org = OrgTree(self.db)
        return self._org

    def can(self, code: str, unit_id: str | None = None) -> bool:
        entries = self.grants.get(code)
        if not entries:
            return False
        if self.api_client is not None and not _scope_allows(self.api_client.scopes, code):
            return False
        for scope, scope_unit, include_sub in entries:
            if scope == "global":
                return True
            if unit_id is None:
                continue
            if unit_id == scope_unit or (include_sub and unit_id in self.org.subtree(scope_unit)):
                return True
        return False

    def can_any_scope(self, code: str) -> bool:
        if self.api_client is not None and not _scope_allows(self.api_client.scopes, code):
            return False
        return bool(self.grants.get(code))

    def units_for(self, code: str) -> set[str] | None:
        """None = all units (global); otherwise the set of unit ids where `code` applies."""
        entries = self.grants.get(code) or []
        if self.api_client is not None and not _scope_allows(self.api_client.scopes, code):
            return set()
        units: set[str] = set()
        for scope, scope_unit, include_sub in entries:
            if scope == "global":
                return None
            units |= self.org.subtree(scope_unit) if include_sub else {scope_unit}
        return units

    def require(self, code: str, unit_id: str | None = None, target_type: str | None = None, target_id: str | None = None):
        ok = self.can(code, unit_id) if unit_id is not None else self.can_any_scope(code)
        if not ok:
            self.deny(f"perm:{code}", target_type, target_id)
            raise Forbidden(details={"permission": code})

    def deny(self, what: str, target_type: str | None = None, target_id: str | None = None, reason: str | None = None):
        # Queued, not written here: the request transaction may hold the DB write lock (SQLite). The queue is
        # flushed by the dependency teardown after that transaction is rolled back/committed (see _finalize).
        self._deny_queue.append(self._entry("access_denied", target_type, target_id, result="denied", reason=reason or what))

    # ------------------------------------------------------------- audit ----
    def _entry(self, action, target_type=None, target_id=None, result="success", old=None, new=None, reason=None):
        label = None
        if self.user:
            label = self.user.username
        if self.api_client:
            label = f"api:{self.api_client.name}"
        return {
            "actor_user_id": self.uid, "actor_label": label, "action": action, "target_type": target_type,
            "target_id": target_id, "result": result, "ip": self.ip, "user_agent": self.user_agent,
            "session_id": self.session.id if self.session else None, "old": old, "new": new, "reason": reason,
            "at": utcnow(),
        }

    def audit(self, action: str, target_type: str | None = None, target_id: str | None = None, *, result="success",
              old=None, new=None, reason=None, immediate=False):
        e = self._entry(action, target_type, target_id, result, old, new, reason)
        if immediate:  # failure/denial records: kept even if the business transaction rolls back
            self._deny_queue.append(e)
        else:
            self._pending_audit.append(e)

    def commit(self):
        self.db.commit()
        if self._pending_audit:
            entries, self._pending_audit = self._pending_audit, []
            audit_mod.write(entries)


def _scope_allows(scopes: list | None, code: str) -> bool:
    if not scopes:
        return False
    for s in scopes:
        if s == "*" or s == code or (s.endswith(".*") and code.startswith(s[:-1])):
            return True
    return False


def client_ip(request: Request) -> str | None:
    if settings.trusted_proxy_count > 0:
        fwd = request.headers.get("x-forwarded-for")
        if fwd:
            parts = [p.strip() for p in fwd.split(",") if p.strip()]
            if len(parts) >= settings.trusted_proxy_count:
                return parts[-settings.trusted_proxy_count]
    return request.client.host if request.client else None


def load_user_context(ctx: Ctx) -> Ctx:
    db, user = ctx.db, ctx.user
    now = utcnow()
    rows = db.execute(
        select(UserRole, Role.code).join(Role, Role.id == UserRole.role_id).where(
            UserRole.user_id == user.id,
            or_(UserRole.valid_from.is_(None), UserRole.valid_from <= now),
            or_(UserRole.valid_until.is_(None), UserRole.valid_until > now),
        )
    ).all()
    role_ids = {ur.role_id for ur, _ in rows}
    perms_by_role: dict[str, list[str]] = {}
    if role_ids:
        for rid, code in db.execute(select(RolePermission.role_id, RolePermission.permission_code).where(RolePermission.role_id.in_(role_ids))):
            perms_by_role.setdefault(rid, []).append(code)
    for ur, rcode in rows:
        ctx.role_codes.add(rcode)
        ctx.role_ids.add(ur.role_id)
        for p in perms_by_role.get(ur.role_id, []):
            ctx.grants.setdefault(p, []).append((ur.scope, ur.scope_org_unit_id, ur.include_subunits))
    if user.employee_id:
        ctx.employee = db.get(Employee, user.employee_id)
        today = date.today()
        for ep in db.execute(select(EmployeePosition).where(
            EmployeePosition.employee_id == user.employee_id,
            EmployeePosition.start_date <= today,
            or_(EmployeePosition.end_date.is_(None), EmployeePosition.end_date >= today),
        )).scalars():
            ctx.own_unit_ids.add(ep.org_unit_id)
            ctx.position_ids.add(ep.position_id)
        if ctx.employee and ctx.employee.primary_org_unit_id:
            ctx.own_unit_ids.add(ctx.employee.primary_org_unit_id)
    if user.clearance_level_id:
        lvl = db.get(ConfidentialityLevel, user.clearance_level_id)
        if lvl:
            ctx.clearance_rank = lvl.rank
    if any(scope == "global" for scope, _, _ in ctx.grants.get("system.full_access", [])):
        # Enforced here, server-side: every permission at organisation scope and the highest clearance.
        # Formal approval stays with the approved authority (FULL_ACCESS_EXCLUDED); MFA and audit still apply.
        from .catalog import FULL_ACCESS_EXCLUDED, PERMISSION_CODES
        ctx.full_access = True
        for code in PERMISSION_CODES - FULL_ACCESS_EXCLUDED:
            ctx.grants[code] = [("global", None, True)]
        ctx.clearance_rank = max([ctx.clearance_rank, *[lv.rank for lv in db.execute(select(ConfidentialityLevel)).scalars()]])
    return ctx


def _authenticate(request: Request, db: Session) -> Ctx:
    ctx = Ctx(db=db, ip=client_ip(request), user_agent=request.headers.get("user-agent"))
    auth = request.headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        return _auth_api_key(ctx, auth[7:].strip())
    token = request.cookies.get(SESSION_COOKIE)
    if not token:
        raise Unauthorized()
    sess = db.execute(select(UserSession).where(UserSession.token_hash == sha256_hex(token))).scalar_one_or_none()
    now = utcnow()
    if not sess or sess.revoked_at or sess.expires_at <= now:
        raise Unauthorized("انتهت الجلسة، يرجى تسجيل الدخول مجددًا", "session_expired")
    idle = timedelta(minutes=settings.session_idle_minutes)
    if sess.last_seen_at and now - sess.last_seen_at > idle:
        sess.revoked_at, sess.revoked_reason = now, "idle_timeout"
        db.commit()
        raise Unauthorized("انتهت الجلسة بسبب عدم النشاط", "session_idle")
    user = db.get(User, sess.user_id)
    if not user or user.status != "active":
        raise Unauthorized("الحساب غير نشط", "account_inactive")
    # CSRF: unsafe methods must echo the per-session token in a header.
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        import hmac
        sent = request.headers.get("x-csrf-token", "")
        if not sent or not hmac.compare_digest(sent, sess.csrf_token):
            raise Forbidden("رمز الحماية من التزوير غير صالح", "csrf_failed")
    if not sess.last_seen_at or (now - sess.last_seen_at).total_seconds() > 30:
        sess.last_seen_at = now
        user.last_activity_at = now
        db.commit()
    ctx.user, ctx.session = user, sess
    request.state.session_id = sess.id
    return load_user_context(ctx)


def _auth_api_key(ctx: Ctx, raw: str) -> Ctx:
    # format: eims_<prefix>_<secret>
    parts = raw.split("_", 2)
    if len(parts) != 3 or parts[0] != "eims":
        raise Unauthorized("مفتاح API غير صالح", "invalid_api_key")
    client = ctx.db.execute(select(ApiClient).where(ApiClient.key_prefix == parts[1])).scalar_one_or_none()
    import hmac
    if not client or not client.is_active or not hmac.compare_digest(client.key_hash, sha256_hex(raw)):
        audit_mod.write([{"action": "api_auth_failed", "result": "denied", "ip": ctx.ip, "target_type": "api_client", "target_id": parts[1]}])
        raise Unauthorized("مفتاح API غير صالح", "invalid_api_key")
    if client.expires_at and client.expires_at <= utcnow():
        raise Unauthorized("انتهت صلاحية مفتاح API", "api_key_expired")
    user = ctx.db.get(User, client.service_user_id)
    if not user or user.status != "active":
        raise Unauthorized("حساب الخدمة غير نشط", "account_inactive")
    client.last_used_at = utcnow()
    ctx.db.commit()
    ctx.user, ctx.api_client = user, client
    return load_user_context(ctx)


def _finalize(ctx: Ctx) -> None:
    """Dependency teardown: end any open transaction, then persist queued denial/failure audit records."""
    if ctx._deny_queue:
        try:
            ctx.db.rollback()  # no-op after a successful commit; discards work of a failed request
        except Exception:  # pragma: no cover
            pass
        entries, ctx._deny_queue = ctx._deny_queue, []
        audit_mod.write(entries)


def get_ctx(request: Request, db: Session = Depends(get_db)):
    ctx = _authenticate(request, db)
    if ctx.session is not None and ctx.session.pending_mfa:
        allowed = request.url.path.rstrip("/").endswith(("/auth/mfa/verify", "/auth/mfa/enroll", "/auth/mfa/activate", "/auth/logout", "/auth/me"))
        if not allowed:
            raise Unauthorized("يلزم إكمال التحقق بخطوتين", "mfa_required")
    if ctx.user is not None and ctx.user.must_change_password and ctx.session is not None:
        p = request.url.path.rstrip("/")
        if not p.endswith(("/auth/change-password", "/auth/logout", "/auth/me", "/auth/mfa/verify", "/auth/mfa/enroll", "/auth/mfa/activate")):
            raise Forbidden("يجب تغيير كلمة المرور قبل المتابعة", "password_change_required")
    try:
        yield ctx
    finally:
        _finalize(ctx)


def get_ctx_allow_pending(request: Request, db: Session = Depends(get_db)):
    ctx = _authenticate(request, db)
    try:
        yield ctx
    finally:
        _finalize(ctx)


def public_ctx(request: Request, db: Session = Depends(get_db)):
    ctx = Ctx(db=db, ip=client_ip(request), user_agent=request.headers.get("user-agent"))
    try:
        yield ctx
    finally:
        _finalize(ctx)


def require_recent_mfa(ctx: Ctx) -> None:
    """Step-up check for high-risk actions (when the account has MFA)."""
    if ctx.api_client is not None:
        return
    if not ctx.user.mfa_enabled:
        if settings.mfa_enforce:
            raise Forbidden("هذا الإجراء يتطلب تفعيل التحقق بخطوتين لحسابك", "mfa_enrollment_required")
        return
    v = ctx.session.mfa_verified_at if ctx.session else None
    if not v or utcnow() - v > timedelta(minutes=settings.step_up_minutes):
        raise Forbidden("يتطلب هذا الإجراء إعادة التحقق برمز المصادقة", "step_up_required")
