"""Authentication: login, MFA (TOTP), sessions, password change."""
from __future__ import annotations

from datetime import timedelta

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import select

from ..config import settings
from ..core import audit
from ..core.codes import qr_svg
from ..core.context import SESSION_COOKIE, Ctx, client_ip, get_ctx, get_ctx_allow_pending, load_user_context, public_ctx, require_recent_mfa
from ..core.crypto import decrypt_field, encrypt_field, random_token, sha256_hex
from ..core.errors import AppError, Forbidden, Unauthorized, Validation
from ..core.security import (hash_password, needs_rehash, new_totp_secret, otpauth_uri, password_policy_errors,
                             rate_limiter, verify_password, verify_totp)
from ..models import Role, User, UserRole, UserSession, utcnow
from .common import iso, unit_names
from .settings_api import public_settings

router = APIRouter(prefix="/auth", tags=["auth"])


class LoginIn(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=256)


class CodeIn(BaseModel):
    code: str = Field(min_length=6, max_length=8)


class ChangePasswordIn(BaseModel):
    current_password: str
    new_password: str = Field(min_length=1, max_length=256)


def _requires_mfa(db, user: User) -> bool:
    rows = db.execute(select(Role.requires_mfa).join(UserRole, UserRole.role_id == Role.id).where(UserRole.user_id == user.id)).scalars()
    return any(rows)


def _set_cookie(resp: Response, token: str) -> None:
    resp.set_cookie(SESSION_COOKIE, token, httponly=True, secure=settings.secure_cookies, samesite="strict",
                    max_age=settings.session_absolute_hours * 3600, path="/")


@router.post("/login")
def login(body: LoginIn, request: Request, response: Response, ctx: Ctx = Depends(public_ctx)):
    db = ctx.db
    ip = client_ip(request) or "?"
    uname = body.username.strip().lower()
    if not rate_limiter.hit(f"login-ip:{ip}", 30, 300) or not rate_limiter.hit(f"login-user:{uname}", 10, 900):
        audit.write([{"action": "login_rate_limited", "result": "denied", "ip": ip, "target_type": "user", "target_id": uname}])
        audit.security_event("login_rate_limited", "high", ip=ip, username=uname)
        raise AppError("محاولات كثيرة، يرجى المحاولة لاحقًا", "rate_limited", 429)
    user = db.execute(select(User).where(User.username == uname)).scalar_one_or_none()
    now = utcnow()
    ok = verify_password(user.password_hash if user else None, body.password)
    if user and user.locked_until and user.locked_until > now:
        audit.write([{"action": "login_failed", "result": "denied", "ip": ip, "actor_user_id": user.id,
                      "target_type": "user", "target_id": user.id, "reason": "account_locked"}])
        raise AppError("الحساب مقفل مؤقتًا بسبب محاولات دخول فاشلة متكررة", "account_locked", 423)
    if not user or not ok:
        if user:
            user.failed_logins = (user.failed_logins or 0) + 1
            if user.failed_logins >= settings.lockout_threshold:
                user.locked_until = now + timedelta(minutes=settings.lockout_minutes)
                user.failed_logins = 0
                audit.security_event("account_locked", "high", user_id=user.id, ip=ip)
            db.commit()
        audit.write([{"action": "login_failed", "result": "denied", "ip": ip, "actor_user_id": user.id if user else None,
                      "target_type": "user", "target_id": user.id if user else uname,
                      "user_agent": request.headers.get("user-agent")}])
        raise Unauthorized("اسم المستخدم أو كلمة المرور غير صحيحة", "invalid_credentials")
    if user.status != "active" or user.is_service_account:
        audit.write([{"action": "login_failed", "result": "denied", "ip": ip, "actor_user_id": user.id,
                      "target_type": "user", "target_id": user.id, "reason": f"status={user.status}"}])
        raise Unauthorized("الحساب غير نشط، تواصل مع مسؤول النظام", "account_inactive")
    if needs_rehash(user.password_hash):
        user.password_hash = hash_password(body.password)
    user.failed_logins, user.locked_until, user.last_login_at = 0, None, now
    token = random_token(32)
    pending = bool(user.mfa_enabled) or (settings.mfa_enforce and _requires_mfa(db, user))
    sess = UserSession(user_id=user.id, token_hash=sha256_hex(token), csrf_token=random_token(24), ip=ip,
                       user_agent=(request.headers.get("user-agent") or "")[:300], pending_mfa=pending,
                       expires_at=now + timedelta(hours=settings.session_absolute_hours), last_seen_at=now)
    db.add(sess)
    db.commit()
    _set_cookie(response, token)
    audit.write([{"action": "login", "actor_user_id": user.id, "actor_label": user.username, "ip": ip,
                  "session_id": sess.id, "target_type": "user", "target_id": user.id,
                  "user_agent": request.headers.get("user-agent")}])
    return {"ok": True, "csrf_token": sess.csrf_token, "user_id": user.id, "mfa_required": bool(user.mfa_enabled),
            "mfa_enrollment_required": pending and not user.mfa_enabled,
            "must_change_password": user.must_change_password}


@router.post("/logout")
def logout(response: Response, ctx: Ctx = Depends(get_ctx_allow_pending)):
    if ctx.session:
        ctx.session.revoked_at, ctx.session.revoked_reason = utcnow(), "logout"
    ctx.audit("logout", "user", ctx.uid)
    ctx.commit()
    response.delete_cookie(SESSION_COOKIE, path="/")
    return {"ok": True}


@router.get("/me")
def me(ctx: Ctx = Depends(get_ctx_allow_pending)):
    u = ctx.user
    perms = {code: [{"scope": s, "unit_id": un, "sub": inc} for s, un, inc in entries] for code, entries in ctx.grants.items()}
    emp = ctx.employee
    units = unit_names(ctx.db, ctx.own_unit_ids)
    return {
        "user": {"id": u.id, "username": u.username, "display_name": u.display_name, "email": u.email,
                 "preferred_lang": u.preferred_lang, "mfa_enabled": u.mfa_enabled, "is_demo": u.is_demo,
                 "must_change_password": u.must_change_password, "last_login_at": iso(u.last_login_at)},
        "employee": {"id": emp.id, "name": emp.full_name_ar, "employee_no": emp.employee_no,
                     "unit_id": emp.primary_org_unit_id} if emp else None,
        "units": [{"id": k, "name": v} for k, v in units.items()],
        "roles": sorted(ctx.role_codes), "permissions": perms, "clearance_rank": ctx.clearance_rank,
        "role_names": {r.code: r.name_ar for r in ctx.db.execute(select(Role).where(Role.id.in_(ctx.role_ids))).scalars()} if ctx.role_ids else {},
        "csrf_token": ctx.session.csrf_token if ctx.session else None,
        "pending_mfa": bool(ctx.session and ctx.session.pending_mfa),
        "mfa_verified_at": iso(ctx.session.mfa_verified_at) if ctx.session else None,
        "settings": public_settings(ctx.db),
    }


@router.post("/mfa/verify")
def mfa_verify(body: CodeIn, ctx: Ctx = Depends(get_ctx_allow_pending)):
    u = ctx.user
    if not rate_limiter.hit(f"mfa:{u.id}", 8, 300):
        raise AppError("محاولات كثيرة، انتظر قليلًا", "rate_limited", 429)
    secret = decrypt_field(u.mfa_secret_enc) if u.mfa_enabled else None
    if not secret or not verify_totp(secret, body.code, replay_key=u.id):
        ctx.audit("mfa_failed", "user", u.id, result="denied", immediate=True)
        raise Unauthorized("رمز التحقق غير صحيح", "invalid_mfa_code")
    ctx.session.pending_mfa = False
    ctx.session.mfa_verified_at = utcnow()
    ctx.audit("mfa_verified", "user", u.id)
    ctx.commit()
    return {"ok": True}


@router.post("/mfa/enroll")
def mfa_enroll(ctx: Ctx = Depends(get_ctx_allow_pending)):
    u = ctx.user
    if u.mfa_enabled:
        require_recent_mfa(ctx)
    secret = new_totp_secret()
    # Kept as *pending*: the active secret (if any) keeps working until the new one is confirmed.
    u.mfa_pending_secret_enc = encrypt_field(secret)
    ctx.audit("mfa_enroll_started", "user", u.id)
    ctx.commit()
    uri = otpauth_uri(secret, u.username, public_settings(ctx.db).get("org_short_name") or "NACDW-EIMS")
    return {"secret": secret, "otpauth_uri": uri, "qr_svg": qr_svg(uri, 200)}


@router.post("/mfa/activate")
def mfa_activate(body: CodeIn, ctx: Ctx = Depends(get_ctx_allow_pending)):
    u = ctx.user
    secret = decrypt_field(u.mfa_pending_secret_enc)
    if not secret:
        raise Validation("لا توجد عملية تفعيل قائمة؛ ابدأ التفعيل من جديد")
    if not rate_limiter.hit(f"mfa:{u.id}", 8, 300):
        raise AppError("محاولات كثيرة، انتظر قليلًا", "rate_limited", 429)
    if not verify_totp(secret, body.code, replay_key=u.id):
        raise Validation("رمز التحقق غير صحيح، تأكد من ضبط الوقت في جهازك")
    u.mfa_secret_enc, u.mfa_pending_secret_enc = u.mfa_pending_secret_enc, None
    u.mfa_enabled, u.mfa_enrolled_at = True, utcnow()
    ctx.session.pending_mfa = False
    ctx.session.mfa_verified_at = utcnow()
    ctx.audit("mfa_enabled", "user", u.id)
    ctx.commit()
    return {"ok": True}


@router.post("/change-password")
def change_password(body: ChangePasswordIn, ctx: Ctx = Depends(get_ctx)):
    u = ctx.user
    if not verify_password(u.password_hash, body.current_password):
        ctx.audit("password_change_failed", "user", u.id, result="denied", immediate=True)
        raise Validation("كلمة المرور الحالية غير صحيحة")
    errs = password_policy_errors(body.new_password, u.username)
    if verify_password(u.password_hash, body.new_password):
        errs.append("كلمة المرور الجديدة يجب أن تختلف عن الحالية")
    if errs:
        raise Validation("كلمة المرور لا تستوفي سياسة الأمان", errs)
    u.password_hash = hash_password(body.new_password)
    u.must_change_password = False
    u.password_changed_at = utcnow()
    for s in ctx.db.execute(select(UserSession).where(UserSession.user_id == u.id, UserSession.revoked_at.is_(None),
                                                      UserSession.id != ctx.session.id)).scalars():
        s.revoked_at, s.revoked_reason = utcnow(), "password_changed"
    ctx.audit("password_changed", "user", u.id)
    ctx.commit()
    return {"ok": True}


@router.get("/sessions")
def my_sessions(ctx: Ctx = Depends(get_ctx)):
    rows = ctx.db.execute(select(UserSession).where(UserSession.user_id == ctx.uid, UserSession.revoked_at.is_(None),
                                                    UserSession.expires_at > utcnow()).order_by(UserSession.created_at.desc())).scalars()
    return [{"id": s.id, "ip": s.ip, "user_agent": s.user_agent, "created_at": iso(s.created_at),
             "last_seen_at": iso(s.last_seen_at), "current": s.id == ctx.session.id} for s in rows]


@router.post("/sessions/{sid}/revoke")
def revoke_my_session(sid: str, ctx: Ctx = Depends(get_ctx)):
    s = ctx.db.get(UserSession, sid)
    if not s or s.user_id != ctx.uid:
        raise Forbidden()
    s.revoked_at, s.revoked_reason = utcnow(), "user_revoked"
    ctx.audit("session_revoked", "session", sid)
    ctx.commit()
    return {"ok": True}
