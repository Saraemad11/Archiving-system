"""Integration & API management + the versioned Task Management contract.

Management (integration.manage, interactive users only):
  API clients (service accounts + scoped keys), webhook subscriptions, deliveries,
  integration logs and read-only adapter status.

Inbound contract v1 (API key only: ``Authorization: Bearer eims_<prefix>_<secret>``):
  PUT  /integration/v1/tasks/{system}/{external_id}   idempotent upsert (ExternalTaskLink)
  GET  /integration/v1/tasks/changes?since=ISO          change feed with external links
  POST /integration/v1/tasks/{task_id}/status           requires Idempotency-Key
  An ``Idempotency-Key`` header replays the stored response for the same body and
  returns 409 when the same key is reused with a different body. Every inbound call
  is written to IntegrationLog.
"""
from __future__ import annotations

import json
import re
import secrets
import string
import time as _time
from datetime import datetime, timezone
from typing import Any, Callable
from urllib.parse import urlparse

from fastapi import APIRouter, Body, Depends, Header, Query
from fastapi import Request as HttpRequest
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from ..config import settings
from ..core import signals
from ..core.catalog import PERMISSIONS, PERMISSION_CODES
from ..core.context import Ctx, get_ctx, require_recent_mfa
from ..core.crypto import encrypt_field, random_token, sha256_hex
from ..core.errors import AppError, Conflict, Forbidden, NotFound, Validation
from ..core.numbering import next_number
from ..core.security import hash_password
from ..models import (ApiClient, ConfidentialityLevel, EmailOutbox, ExternalTaskLink, IdempotencyKey, IntegrationConfig,
                      IntegrationLog, Request, Role, Task, TaskAssignee, User, UserRole, WebhookDelivery,
                      WebhookSubscription, utcnow)
from ..models.work import TASK_STATUSES
from ..services.integration_adapter import ADAPTERS, get_adapter, task_event_payload
from ..services.requests import can_view_request
from .common import Page, iso
from .reports import visible_tasks_filter

router = APIRouter(prefix="/integration", tags=["integration"])

_PREFIX_ALPH = string.ascii_lowercase + string.digits
SYSTEM_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,39}$")
EVENT_RE = re.compile(r"^(\*|[a-z_]+(\.[a-z_]+)*(\.\*)?)$")
PRIORITIES = ("low", "normal", "high", "urgent")
ADAPTER_SERVICES = {
    "email": "البريد الإلكتروني (SMTP)", "ocr": "التعرف الضوئي على الحروف (OCR)", "clamav": "فحص البرمجيات الخبيثة (ClamAV)",
    "esign": "التوقيع الإلكتروني", "task_management": "نظام إدارة المهام الخارجي",
}
KEY_NOTICE = "انسخ المفتاح الآن؛ لن يُعرض مرة أخرى. يُرسل في الترويسة: Authorization: Bearer <المفتاح>"
SECRET_NOTICE = ("انسخ السر الآن؛ لن يُعرض مرة أخرى. كل طلب يحمل الترويسة X-EIMS-Signature: sha256=<HMAC-SHA256 لجسم الطلب "
                 "باستخدام هذا السر> إضافة إلى X-EIMS-Event و X-EIMS-Delivery.")


# ============================================================ management ====
def _manager(ctx: Ctx) -> None:
    if ctx.api_client is not None:
        raise Forbidden("إدارة التكاملات متاحة للمستخدمين التفاعليين فقط وليس لمفاتيح API", "api_client_not_allowed")
    ctx.require("integration.manage")


def _valid_scope(s: str) -> bool:
    if s in PERMISSION_CODES:
        return True
    if s.endswith(".*") and len(s) > 2:
        prefix = s[:-1]
        return any(c.startswith(prefix) for c in PERMISSION_CODES)
    return False


def _check_scopes(scopes: list[str]) -> list[str]:
    clean = sorted({s.strip() for s in scopes if s and s.strip()})
    if not clean:
        raise Validation("حدد نطاقًا واحدًا على الأقل لمفتاح API")
    bad = [s for s in clean if not _valid_scope(s)]
    if bad:
        raise Validation("نطاقات غير صالحة (استخدم رمز صلاحية أو فئة مثل tasks.*): " + "، ".join(bad))
    return clean


def _roles_for(ctx: Ctx, codes: list[str]) -> list[Role]:
    if not codes:
        return []
    ctx.require("users.assign_roles")
    roles = ctx.db.execute(select(Role).where(Role.code.in_(codes))).scalars().all()
    missing = set(codes) - {r.code for r in roles}
    if missing:
        raise Validation("أدوار غير موجودة: " + "، ".join(sorted(missing)))
    protected = [r.code for r in roles if r.is_protected]
    if protected:
        raise Validation("لا يمكن إسناد الأدوار المحمية لحسابات الخدمة: " + "، ".join(protected))
    return roles


def _new_key(db) -> tuple[str, str]:
    for _ in range(20):
        prefix = "".join(secrets.choice(_PREFIX_ALPH) for _ in range(10))
        if not db.execute(select(ApiClient.id).where(ApiClient.key_prefix == prefix)).first():
            return prefix, f"eims_{prefix}_{secrets.token_urlsafe(32)}"
    raise RuntimeError("could not allocate key prefix")  # pragma: no cover


def _client(db, c: ApiClient) -> dict:
    u = db.get(User, c.service_user_id)
    roles = db.execute(select(Role.code, Role.name_ar).join(UserRole, UserRole.role_id == Role.id).where(
        UserRole.user_id == c.service_user_id)).all()
    return {"id": c.id, "name": c.name, "key_prefix": c.key_prefix, "scopes": c.scopes or [],
            "service_user": {"id": u.id, "username": u.username, "status": u.status} if u else None,
            "roles": [{"code": code, "name_ar": name} for code, name in roles], "is_active": c.is_active,
            "expires_at": iso(c.expires_at), "last_used_at": iso(c.last_used_at), "created_by": c.created_by,
            "created_at": iso(c.created_at)}


def _naive(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is not None:
        dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


@router.get("/scopes")
def list_scopes(ctx: Ctx = Depends(get_ctx)):
    _manager(ctx)
    groups: dict[str, list[str]] = {}
    for code, *_ in PERMISSIONS:
        groups.setdefault(code.split(".")[0], []).append(code)
    return {
        "permissions": [{"code": c, "category": cat, "name_ar": ar, "name_en": en, "sensitive": sens}
                        for c, cat, ar, en, sens in PERMISSIONS],
        "wildcards": [{"scope": f"{g}.*", "codes": codes} for g, codes in sorted(groups.items())],
        "note": "النطاق يحدّ من صلاحيات حساب الخدمة ولا يمنح صلاحية لا يملكها دوره.",
    }


@router.get("/clients")
def list_clients(ctx: Ctx = Depends(get_ctx)):
    _manager(ctx)
    rows = ctx.db.execute(select(ApiClient).order_by(ApiClient.created_at.desc())).scalars().all()
    return {"items": [_client(ctx.db, c) for c in rows]}


class ClientIn(BaseModel):
    name: str = Field(min_length=2, max_length=190)
    scopes: list[str] = Field(min_length=1, max_length=100)
    role_codes: list[str] = Field(default_factory=list, max_length=20)
    expires_at: datetime | None = None


@router.post("/clients")
def create_client(body: ClientIn, ctx: Ctx = Depends(get_ctx)):
    _manager(ctx)
    require_recent_mfa(ctx)
    db = ctx.db
    scopes = _check_scopes(body.scopes)
    roles = _roles_for(ctx, body.role_codes)
    expires = _naive(body.expires_at)
    if expires and expires <= utcnow():
        raise Validation("تاريخ انتهاء الصلاحية يجب أن يكون في المستقبل")
    prefix, raw = _new_key(db)
    internal = db.execute(select(ConfidentialityLevel).where(ConfidentialityLevel.code == "internal")).scalar_one_or_none()
    user = User(username=f"svc_{prefix}", display_name=f"حساب خدمة: {body.name.strip()}"[:190],
                password_hash=hash_password(random_token(32)), status="active", must_change_password=False,
                is_service_account=True, clearance_level_id=internal.id if internal else None, created_by=ctx.uid,
                status_reason="حساب خدمة لعميل تكامل")
    db.add(user)
    db.flush()
    for r in roles:
        db.add(UserRole(user_id=user.id, role_id=r.id, scope="global", assigned_by=ctx.uid,
                        reason=f"عميل تكامل: {body.name.strip()}"[:500]))
    c = ApiClient(name=body.name.strip(), key_prefix=prefix, key_hash=sha256_hex(raw), scopes=scopes,
                  service_user_id=user.id, is_active=True, expires_at=expires, created_by=ctx.uid)
    db.add(c)
    db.flush()
    ctx.audit("integration.client_create", "api_client", c.id, new={
        "name": c.name, "prefix": prefix, "scopes": scopes, "roles": [r.code for r in roles],
        "service_user": user.username, "expires_at": iso(expires)})
    ctx.commit()
    return {"client": _client(db, c), "api_key": raw, "notice": KEY_NOTICE}


def _load_client(ctx: Ctx, cid: str) -> ApiClient:
    c = ctx.db.get(ApiClient, cid)
    if not c:
        raise NotFound()
    return c


@router.get("/clients/{cid}")
def get_client(cid: str, ctx: Ctx = Depends(get_ctx)):
    _manager(ctx)
    return _client(ctx.db, _load_client(ctx, cid))


class ClientUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=190)
    scopes: list[str] | None = Field(default=None, max_length=100)
    role_codes: list[str] | None = Field(default=None, max_length=20)
    expires_at: datetime | None = None
    is_active: bool | None = None


@router.patch("/clients/{cid}")
def update_client(cid: str, body: ClientUpdate, ctx: Ctx = Depends(get_ctx)):
    _manager(ctx)
    db = ctx.db
    c = _load_client(ctx, cid)
    old = _client(db, c)
    data = body.model_dump(exclude_unset=True)
    if "name" in data and data["name"]:
        c.name = data["name"].strip()
    if "scopes" in data and data["scopes"] is not None:
        c.scopes = _check_scopes(data["scopes"])
    if "expires_at" in data:
        c.expires_at = _naive(data["expires_at"])
    if "role_codes" in data and data["role_codes"] is not None:
        roles = _roles_for(ctx, data["role_codes"])
        for ur in db.execute(select(UserRole).where(UserRole.user_id == c.service_user_id)).scalars():
            db.delete(ur)
        db.flush()
        for r in roles:
            db.add(UserRole(user_id=c.service_user_id, role_id=r.id, scope="global", assigned_by=ctx.uid,
                            reason=f"عميل تكامل: {c.name}"[:500]))
    if "is_active" in data and data["is_active"] is not None:
        c.is_active = data["is_active"]
        u = db.get(User, c.service_user_id)
        if u:
            u.status = "active" if c.is_active else "inactive"
    db.flush()
    new = _client(db, c)
    ctx.audit("integration.client_update", "api_client", c.id,
              old={k: old[k] for k in ("name", "scopes", "roles", "is_active", "expires_at")},
              new={k: new[k] for k in ("name", "scopes", "roles", "is_active", "expires_at")})
    ctx.commit()
    return new


@router.post("/clients/{cid}/rotate")
def rotate_client(cid: str, ctx: Ctx = Depends(get_ctx)):
    _manager(ctx)
    require_recent_mfa(ctx)
    db = ctx.db
    c = _load_client(ctx, cid)
    old_prefix = c.key_prefix
    prefix, raw = _new_key(db)
    c.key_prefix, c.key_hash = prefix, sha256_hex(raw)
    ctx.audit("integration.client_rotate", "api_client", c.id, old={"prefix": old_prefix}, new={"prefix": prefix})
    ctx.commit()
    return {"client": _client(db, c), "api_key": raw, "notice": KEY_NOTICE + " — المفتاح السابق أُلغي فورًا."}


class ReasonIn(BaseModel):
    reason: str | None = Field(default=None, max_length=1000)


@router.post("/clients/{cid}/revoke")
def revoke_client(cid: str, body: ReasonIn | None = None, ctx: Ctx = Depends(get_ctx)):
    _manager(ctx)
    db = ctx.db
    c = _load_client(ctx, cid)
    c.is_active = False
    u = db.get(User, c.service_user_id)
    if u:
        u.status, u.status_reason = "inactive", "إلغاء مفتاح API"
    ctx.audit("integration.client_revoke", "api_client", c.id, reason=body.reason if body else None)
    ctx.commit()
    return _client(db, c)


# --------------------------------------------------------------- webhooks ---
def _check_url(url: str) -> str:
    u = urlparse(url.strip())
    if u.scheme not in ("http", "https") or not u.netloc:
        raise Validation("عنوان الاستقبال يجب أن يكون رابط http أو https صالحًا")
    if settings.is_production and u.scheme != "https":
        raise Validation("في بيئة الإنتاج يجب أن يكون عنوان الاستقبال https")
    return url.strip()


def _check_events(events: list[str]) -> list[str]:
    clean = sorted({e.strip() for e in events if e and e.strip()})
    if not clean:
        raise Validation("حدد حدثًا واحدًا على الأقل")
    bad = [e for e in clean if not EVENT_RE.match(e)]
    if bad:
        raise Validation("أسماء أحداث غير صالحة: " + "، ".join(bad))
    return clean


def _webhook(db, s: WebhookSubscription) -> dict:
    stats = dict(db.execute(select(WebhookDelivery.status, func.count()).where(WebhookDelivery.subscription_id == s.id)
                            .group_by(WebhookDelivery.status)).all())
    return {"id": s.id, "name": s.name, "url": s.url, "events": s.events or [], "is_active": s.is_active,
            "created_by": s.created_by, "created_at": iso(s.created_at),
            "deliveries": {k: int(stats.get(k, 0)) for k in ("pending", "failed", "delivered", "dead")}}


class WebhookIn(BaseModel):
    name: str = Field(min_length=2, max_length=160)
    url: str = Field(min_length=8, max_length=500)
    events: list[str] = Field(min_length=1, max_length=50)
    is_active: bool = True


class WebhookUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=160)
    url: str | None = Field(default=None, min_length=8, max_length=500)
    events: list[str] | None = Field(default=None, max_length=50)
    is_active: bool | None = None


@router.get("/webhooks")
def list_webhooks(ctx: Ctx = Depends(get_ctx)):
    _manager(ctx)
    rows = ctx.db.execute(select(WebhookSubscription).order_by(WebhookSubscription.created_at.desc())).scalars().all()
    return {"items": [_webhook(ctx.db, s) for s in rows]}


@router.post("/webhooks")
def create_webhook(body: WebhookIn, ctx: Ctx = Depends(get_ctx)):
    _manager(ctx)
    secret = random_token(32)
    s = WebhookSubscription(name=body.name.strip(), url=_check_url(body.url), events=_check_events(body.events),
                            secret_enc=encrypt_field(secret), is_active=body.is_active, created_by=ctx.uid)
    ctx.db.add(s)
    ctx.db.flush()
    ctx.audit("integration.webhook_create", "webhook", s.id, new={"name": s.name, "url": s.url, "events": s.events})
    ctx.commit()
    return {"webhook": _webhook(ctx.db, s), "secret": secret, "notice": SECRET_NOTICE}


def _load_webhook(ctx: Ctx, wid: str) -> WebhookSubscription:
    s = ctx.db.get(WebhookSubscription, wid)
    if not s:
        raise NotFound()
    return s


@router.patch("/webhooks/{wid}")
def update_webhook(wid: str, body: WebhookUpdate, ctx: Ctx = Depends(get_ctx)):
    _manager(ctx)
    s = _load_webhook(ctx, wid)
    old = {"name": s.name, "url": s.url, "events": s.events, "is_active": s.is_active}
    if body.name is not None:
        s.name = body.name.strip()
    if body.url is not None:
        s.url = _check_url(body.url)
    if body.events is not None:
        s.events = _check_events(body.events)
    if body.is_active is not None:
        s.is_active = body.is_active
    ctx.audit("integration.webhook_update", "webhook", s.id, old=old,
              new={"name": s.name, "url": s.url, "events": s.events, "is_active": s.is_active})
    ctx.commit()
    return _webhook(ctx.db, s)


@router.post("/webhooks/{wid}/rotate-secret")
def rotate_webhook_secret(wid: str, ctx: Ctx = Depends(get_ctx)):
    _manager(ctx)
    s = _load_webhook(ctx, wid)
    secret = random_token(32)
    s.secret_enc = encrypt_field(secret)
    ctx.audit("integration.webhook_rotate_secret", "webhook", s.id)
    ctx.commit()
    return {"webhook": _webhook(ctx.db, s), "secret": secret, "notice": SECRET_NOTICE}


@router.post("/webhooks/{wid}/test")
def test_webhook(wid: str, ctx: Ctx = Depends(get_ctx)):
    """Queue a signed test event for this subscription only (delivered by the webhook_delivery job)."""
    _manager(ctx)
    s = _load_webhook(ctx, wid)
    from ..models import new_id
    eid = new_id()
    d = WebhookDelivery(subscription_id=s.id, event_id=eid, event_type="webhook.test",
                        payload={"id": eid, "type": "webhook.test", "occurred_at": utcnow().isoformat() + "Z",
                                 "api_version": "v1", "data": {"message": "اختبار الاتصال"}},
                        status="pending", next_attempt_at=utcnow())
    ctx.db.add(d)
    ctx.db.flush()
    ctx.audit("integration.webhook_test", "webhook", s.id, new={"delivery": d.id})
    ctx.commit()
    return {"delivery_id": d.id, "status": d.status}


@router.delete("/webhooks/{wid}")
def delete_webhook(wid: str, ctx: Ctx = Depends(get_ctx)):
    _manager(ctx)
    db = ctx.db
    s = _load_webhook(ctx, wid)
    has_history = db.execute(select(WebhookDelivery.id).where(WebhookDelivery.subscription_id == s.id).limit(1)).first()
    if has_history:
        s.is_active = False  # keep the delivery history; stop sending
        result = "deactivated"
    else:
        db.delete(s)
        result = "deleted"
    ctx.audit("integration.webhook_delete", "webhook", wid, new={"result": result})
    ctx.commit()
    return {"ok": True, "result": result}


@router.get("/deliveries")
def list_deliveries(ctx: Ctx = Depends(get_ctx), page: Page = Depends(), status: str | None = None,
                    subscription_id: str | None = None, event_type: str | None = None):
    _manager(ctx)
    stmt = select(WebhookDelivery)
    if status:
        stmt = stmt.where(WebhookDelivery.status == status)
    if subscription_id:
        stmt = stmt.where(WebhookDelivery.subscription_id == subscription_id)
    if event_type:
        stmt = stmt.where(WebhookDelivery.event_type == event_type)
    rows, total = page.apply(ctx.db, stmt.order_by(WebhookDelivery.created_at.desc(), WebhookDelivery.id.desc()))
    subs = {s.id: s.name for s in ctx.db.execute(select(WebhookSubscription)).scalars()}
    items = []
    for (d,) in rows:
        items.append({"id": d.id, "subscription_id": d.subscription_id, "subscription": subs.get(d.subscription_id),
                      "event_id": d.event_id, "event_type": d.event_type, "payload": d.payload, "status": d.status,
                      "attempts": d.attempts, "next_attempt_at": iso(d.next_attempt_at),
                      "last_status_code": d.last_status_code, "last_error": d.last_error,
                      "delivered_at": iso(d.delivered_at), "created_at": iso(d.created_at)})
    return page.wrap(items, total)


@router.post("/deliveries/{did}/retry")
def retry_delivery(did: str, ctx: Ctx = Depends(get_ctx)):
    _manager(ctx)
    d = ctx.db.get(WebhookDelivery, did)
    if not d:
        raise NotFound()
    if d.status == "delivered":
        raise Conflict("تم تسليم هذا الحدث بالفعل")
    old = d.status
    d.status, d.next_attempt_at = "pending", utcnow()
    ctx.audit("integration.delivery_retry", "webhook_delivery", d.id, old={"status": old, "attempts": d.attempts},
              new={"status": "pending"})
    ctx.commit()
    return {"id": d.id, "status": d.status, "next_attempt_at": iso(d.next_attempt_at), "attempts": d.attempts}


@router.get("/logs")
def list_logs(ctx: Ctx = Depends(get_ctx), page: Page = Depends(), system: str | None = None,
              direction: str | None = None, status: str | None = None, client_id: str | None = None):
    _manager(ctx)
    stmt = select(IntegrationLog)
    if system:
        stmt = stmt.where(IntegrationLog.system == system)
    if direction:
        stmt = stmt.where(IntegrationLog.direction == direction)
    if status:
        stmt = stmt.where(IntegrationLog.status == status)
    if client_id:
        stmt = stmt.where(IntegrationLog.client_id == client_id)
    rows, total = page.apply(ctx.db, stmt.order_by(IntegrationLog.created_at.desc(), IntegrationLog.id.desc()))
    return page.wrap([{
        "id": x.id, "direction": x.direction, "system": x.system, "operation": x.operation, "status": x.status,
        "http_status": x.http_status, "client_id": x.client_id, "idempotency_key": x.idempotency_key,
        "detail": x.detail, "duration_ms": x.duration_ms, "created_at": iso(x.created_at)} for (x,) in rows], total)


def adapters_status(db) -> list[dict]:
    """Truthful, read-only status of every external adapter."""
    cfgs = {c.service: c for c in db.execute(select(IntegrationConfig)).scalars()}
    out = []
    for svc, label in ADAPTER_SERVICES.items():
        cfg = cfgs.get(svc)
        extra: dict[str, Any] = {}
        if svc == "email":
            status = "configured" if settings.smtp_host else "not_configured"
            q = dict(db.execute(select(EmailOutbox.status, func.count()).group_by(EmailOutbox.status)).all())
            extra["outbox"] = {k: int(v) for k, v in q.items()}
            detail = ("خادم SMTP مضبوط ويتم الإرسال من صندوق الصادر" if settings.smtp_host else
                      "لم يتم ضبط خادم SMTP (EIMS_SMTP_HOST)؛ رسائل البريد تبقى بحالة not_configured ولا تُرسل")
        elif svc == "clamav":
            status = "configured" if settings.clamav_host else "not_configured"
            detail = ("يتم فحص الملفات عبر ClamAV" if settings.clamav_host else
                      "ClamAV غير مضبوط (EIMS_CLAMAV_HOST)؛ يعمل الفحص المدمج للتحقق من نوع الملف ومحتواه فقط")
        elif svc == "ocr":
            status = "not_configured"
            detail = "لا يوجد محرك OCR مثبت؛ يُستخرج النص من ملفات PDF النصية فقط ولا تُقرأ الصور الممسوحة"
        elif svc == "esign":
            status = "not_configured"
            detail = "لا يوجد مزود توقيع إلكتروني مربوط؛ الاعتماد يتم عبر مسارات العمل الداخلية"
        else:  # task_management
            adapter = get_adapter(db)
            clients = [c for c in db.execute(select(ApiClient).where(ApiClient.is_active.is_(True))).scalars()
                       if any(s in ("tasks.*",) or s.startswith("tasks.") for s in (c.scopes or []))]
            subs = [s for s in db.execute(select(WebhookSubscription).where(WebhookSubscription.is_active.is_(True))).scalars()
                    if any(e in ("*", "task.*", "task.created", "task.updated") for e in (s.events or []))]
            last_in = db.execute(select(func.max(IntegrationLog.created_at)).where(
                IntegrationLog.direction == "inbound", IntegrationLog.operation.like("task.%"))).scalar()
            links = db.execute(select(func.count()).select_from(ExternalTaskLink)).scalar() or 0
            status = "active" if (clients or subs) else "available"
            detail = ("واجهة المهام v1 جاهزة؛ " + (f"{len(clients)} عميل API و{len(subs)} اشتراك webhook نشط"
                                                   if (clients or subs) else "لا يوجد عميل مربوط بعد"))
            extra.update({"adapter": adapter.describe(db), "available_adapters": sorted(ADAPTERS),
                          "api_clients": len(clients), "webhook_subscriptions": len(subs), "linked_tasks": links,
                          "last_inbound_at": iso(last_in)})
        out.append({"service": svc, "label": label, "status": status, "detail": detail,
                    "provider": cfg.provider if cfg else None, "is_enabled": bool(cfg.is_enabled) if cfg else False,
                    "config_status": cfg.status if cfg else None, "last_check_at": iso(cfg.last_check_at) if cfg else None,
                    "last_check_detail": cfg.last_check_detail if cfg else None,
                    "settings": cfg.settings if cfg else {}, **extra})
    return out


@router.get("/adapters")
def adapters(ctx: Ctx = Depends(get_ctx)):
    _manager(ctx)
    return {"items": adapters_status(ctx.db)}


# =========================================================== inbound v1 =====
def _client_ctx(ctx: Ctx) -> None:
    if ctx.api_client is None:
        raise Forbidden("هذه الواجهة مخصصة لعملاء التكامل المصادق عليهم بمفتاح API", "api_key_required")


def _canon(obj) -> str:
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str)


def _log(db, ctx: Ctx, *, system: str, operation: str, status: str, http_status: int, idem: str | None,
         detail: str | None, t0: float) -> None:
    db.add(IntegrationLog(direction="inbound", system=(system or "unknown")[:60], operation=operation[:80], status=status,
                          http_status=http_status, client_id=ctx.api_client.id if ctx.api_client else None,
                          idempotency_key=idem, detail=(detail or "")[:2000] or None,
                          duration_ms=int((_time.perf_counter() - t0) * 1000)))


def _inbound(ctx: Ctx, http: HttpRequest, *, system: str, operation: str, idem: str | None, payload: Any,
             handler: Callable[[], tuple[int, dict]], require_idem: bool = False) -> JSONResponse:
    """Run an inbound integration call: idempotency replay/conflict, logging, error capture."""
    db = ctx.db
    t0 = _time.perf_counter()
    _client_ctx(ctx)
    idem = (idem or "").strip() or None
    if require_idem and not idem:
        _log(db, ctx, system=system, operation=operation, status="error", http_status=400, idem=None,
             detail="missing Idempotency-Key", t0=t0)
        db.commit()
        raise AppError("يلزم إرسال الترويسة Idempotency-Key لهذه العملية", "idempotency_key_required", 400)
    if idem and len(idem) > 120:
        raise Validation("مفتاح منع التكرار طويل جدًا (الحد 120 حرفًا)")
    client_key = ctx.api_client.id
    rhash = sha256_hex(_canon({"method": http.method, "path": http.url.path, "body": payload}))

    def replay() -> JSONResponse | None:
        if not idem:
            return None
        prev = db.execute(select(IdempotencyKey).where(IdempotencyKey.client_key == client_key,
                                                       IdempotencyKey.key == idem)).scalar_one_or_none()
        if prev is None:
            return None
        if prev.request_hash != rhash:
            _log(db, ctx, system=system, operation=operation, status="error", http_status=409, idem=idem,
                 detail="Idempotency-Key reused with a different request", t0=t0)
            db.commit()
            raise Conflict("مفتاح منع التكرار (Idempotency-Key) استُخدم سابقًا مع طلب مختلف", "idempotency_mismatch")
        _log(db, ctx, system=system, operation=operation, status="duplicate", http_status=prev.status_code, idem=idem,
             detail="replayed stored response", t0=t0)
        db.commit()
        return JSONResponse(prev.response, status_code=prev.status_code, headers={"Idempotent-Replayed": "true"})

    r = replay()
    if r is not None:
        return r
    for attempt in range(2):
        try:
            code, body = handler()
            if idem:
                db.add(IdempotencyKey(client_key=client_key, key=idem, request_hash=rhash, status_code=code, response=body))
            _log(db, ctx, system=system, operation=operation, status="ok", http_status=code, idem=idem, detail=None, t0=t0)
            ctx.commit()
            return JSONResponse(body, status_code=code)
        except AppError as e:
            db.rollback()
            ctx._pending_audit.clear()
            _log(db, ctx, system=system, operation=operation, status="error", http_status=e.status, idem=idem,
                 detail=f"{e.code}: {e.message}", t0=t0)
            db.commit()
            raise
        except IntegrityError:
            # a concurrent call created the same idempotency key / external link first
            db.rollback()
            ctx._pending_audit.clear()
            r = replay()
            if r is not None:
                return r
            if attempt == 1:
                _log(db, ctx, system=system, operation=operation, status="error", http_status=409, idem=idem,
                     detail="concurrent conflict", t0=t0)
                db.commit()
                raise Conflict("تعارض متزامن، أعد المحاولة")
        except Exception as e:
            db.rollback()
            ctx._pending_audit.clear()
            _log(db, ctx, system=system, operation=operation, status="error", http_status=500, idem=idem,
                 detail=f"{type(e).__name__}", t0=t0)
            db.commit()
            raise
    raise Conflict("تعارض متزامن، أعد المحاولة")  # pragma: no cover


class ExtTaskIn(BaseModel):
    title: str = Field(min_length=1, max_length=500)
    description: str | None = Field(default=None, max_length=20000)
    status: str = "assigned"
    priority: str = "normal"
    start_at: datetime | None = None
    due_at: datetime | None = None
    progress: int | None = Field(default=None, ge=0, le=100)
    request_id: str | None = None
    assignees: list[str] | None = Field(default=None, max_length=50)  # usernames; omitted = unchanged


class StatusIn(BaseModel):
    status: str
    note: str | None = Field(default=None, max_length=5000)
    progress: int | None = Field(default=None, ge=0, le=100)


def _parse(model, raw: Any):
    try:
        return model.model_validate(raw if raw is not None else {})
    except ValidationError as e:
        details = [{"field": ".".join(str(p) for p in err.get("loc", [])), "message": err.get("msg")} for err in e.errors()]
        raise Validation("بيانات غير صالحة", details)


def _resolve_users(db, usernames: list[str]) -> list[User]:
    names = []
    for n in usernames:
        n = (n or "").strip().lower()
        if n and n not in names:
            names.append(n)
    users = db.execute(select(User).where(User.username.in_(names))).scalars().all() if names else []
    by_name = {u.username: u for u in users if u.status == "active" and not u.is_service_account}
    missing = [n for n in names if n not in by_name]
    if missing:
        raise Validation("مستخدمون غير موجودين أو غير نشطين: " + "، ".join(missing))
    return [by_name[n] for n in names]


def _apply_status(t: Task, status: str, now: datetime) -> None:
    if status not in TASK_STATUSES:
        raise Validation("حالة المهمة غير صالحة", {"allowed": list(TASK_STATUSES)})
    if status == "completed" and t.status != "completed":
        t.completed_at, t.progress = now, 100
    elif status != "completed":
        t.completed_at = None
    t.status = status


def _task_visible(ctx: Ctx, task_id: str) -> bool:
    return ctx.db.execute(select(Task.id).where(Task.id == task_id, visible_tasks_filter(ctx))).first() is not None


def _upsert(ctx: Ctx, system: str, external_id: str, data: ExtTaskIn) -> tuple[int, dict]:
    db = ctx.db
    ctx.require("tasks.create")
    if data.priority not in PRIORITIES:
        raise Validation("الأولوية غير صالحة")
    if data.status not in TASK_STATUSES:
        raise Validation("حالة المهمة غير صالحة", {"allowed": list(TASK_STATUSES)})
    users = None
    if data.assignees is not None:
        if data.assignees:
            ctx.require("tasks.assign")
        users = _resolve_users(db, data.assignees)
    req = None
    if data.request_id:
        req = db.get(Request, data.request_id)
        if not req or not can_view_request(ctx, req):
            raise Validation("الطلب المرتبط غير موجود أو خارج نطاق صلاحية عميل التكامل")
    now = utcnow()
    link = db.execute(select(ExternalTaskLink).where(ExternalTaskLink.system == system,
                                                    ExternalTaskLink.external_id == external_id)).scalar_one_or_none()
    new_assignees: list[str] = []
    if link is None:
        dept = req.department_id if req else None
        if dept is None and users:
            from ..models import Employee
            emp = db.get(Employee, users[0].employee_id) if users[0].employee_id else None
            dept = emp.primary_org_unit_id if emp else None
        t = Task(task_number=next_number(db, "TSK"), request_id=req.id if req else None, title=data.title.strip(),
                 description=data.description, status="pending", priority=data.priority, department_id=dept,
                 start_at=_naive(data.start_at), due_at=_naive(data.due_at), progress=data.progress or 0,
                 source="integration", created_by=ctx.uid)
        _apply_status(t, data.status, now)
        db.add(t)
        db.flush()
        for u in users or []:
            db.add(TaskAssignee(task_id=t.id, user_id=u.id, role="responsible", assigned_by=ctx.uid))
            new_assignees.append(u.id)
        db.add(ExternalTaskLink(task_id=t.id, system=system, external_id=external_id, sync_status="linked",
                                last_synced_at=now))
        db.flush()
        created = True
        summary = f"إنشاء المهمة {t.task_number} من النظام الخارجي {system} ({external_id})"
        ctx.audit("integration.task_create", "task", t.id, new={"system": system, "external_id": external_id,
                                                                "status": t.status, "assignees": new_assignees})
    else:
        t = db.get(Task, link.task_id)
        if t is None or not _task_visible(ctx, t.id):
            raise Conflict("المعرّف الخارجي مرتبط بمهمة خارج نطاق هذا العميل", "external_link_conflict")
        old = {"title": t.title, "description": t.description, "status": t.status, "priority": t.priority,
               "due_at": iso(t.due_at), "start_at": iso(t.start_at), "request_id": t.request_id, "progress": t.progress}
        t.title, t.description, t.priority = data.title.strip(), data.description, data.priority
        t.due_at, t.start_at = _naive(data.due_at), _naive(data.start_at)
        if data.progress is not None:
            t.progress = data.progress
        if req is not None:
            t.request_id = req.id
        if data.status != t.status:
            _apply_status(t, data.status, now)
        if users is not None:
            wanted = {u.id for u in users}
            current = {a.user_id: a for a in db.execute(select(TaskAssignee).where(
                TaskAssignee.task_id == t.id, TaskAssignee.is_active.is_(True))).scalars()}
            for uid, a in current.items():
                if uid not in wanted and a.role != "reviewer":
                    a.is_active, a.ended_at = False, now
            for u in users:
                if u.id not in current:
                    db.add(TaskAssignee(task_id=t.id, user_id=u.id, role="responsible", assigned_by=ctx.uid))
                    new_assignees.append(u.id)
        t.updated_at = now
        link.last_synced_at, link.sync_status = now, "linked"
        db.flush()
        new = {"title": t.title, "description": t.description, "status": t.status, "priority": t.priority,
               "due_at": iso(t.due_at), "start_at": iso(t.start_at), "request_id": t.request_id, "progress": t.progress}
        changed = {k: new[k] for k in new if new[k] != old[k]}
        created = False
        summary = f"تحديث المهمة {t.task_number} من النظام الخارجي {system}" + (
            f" ({'، '.join(changed)})" if changed else " (بدون تغيير)")
        ctx.audit("integration.task_update", "task", t.id, old={k: old[k] for k in changed},
                  new={**changed, "assignees_added": new_assignees, "system": system, "external_id": external_id})
    signals.activity(db, "task", t.id, "integration_sync", summary, ctx.uid, request_id=t.request_id, task_id=t.id)
    if t.request_id:
        signals.activity(db, "request", t.request_id, "task_synced", summary, ctx.uid, request_id=t.request_id, task_id=t.id)
    if new_assignees:
        signals.notify(db, new_assignees, "task.assigned", f"مهمة جديدة: {t.title}", f"مسندة من النظام الخارجي {system}",
                       link=f"/tasks/{t.id}", entity_type="task", entity_id=t.id)
    payload = task_event_payload(db, t, source="integration", system=system, external_id=external_id)
    signals.emit(db, "task.created" if created else "task.updated", payload)
    return (201 if created else 200), {"created": created, "task": payload}


@router.get("/v1/ping")
def ping(http: HttpRequest, ctx: Ctx = Depends(get_ctx)):
    def handler():
        return 200, {"ok": True, "api_version": "v1", "client": ctx.api_client.name,
                     "scopes": ctx.api_client.scopes or [], "service_user": ctx.user.username,
                     "server_time": iso(utcnow())}
    return _inbound(ctx, http, system="api", operation="ping", idem=None, payload=None, handler=handler)


@router.put("/v1/tasks/{system}/{external_id}")
def upsert_task(system: str, external_id: str, http: HttpRequest, raw: Any = Body(None), ctx: Ctx = Depends(get_ctx),
                idempotency_key: str | None = Header(None, alias="Idempotency-Key")):
    def handler():
        if not SYSTEM_RE.match(system):
            raise Validation("اسم النظام الخارجي غير صالح (حروف لاتينية وأرقام و . _ - حتى 40 حرفًا)")
        if not external_id or len(external_id) > 120:
            raise Validation("المعرّف الخارجي غير صالح (حتى 120 حرفًا)")
        return _upsert(ctx, system, external_id, _parse(ExtTaskIn, raw))
    return _inbound(ctx, http, system=system, operation="task.upsert", idem=idempotency_key, payload=raw, handler=handler)


@router.get("/v1/tasks/changes")
def task_changes(http: HttpRequest, ctx: Ctx = Depends(get_ctx), since: str | None = Query(None),
                 system: str | None = Query(None, max_length=40), limit: int = Query(100, ge=1, le=500)):
    def handler():
        ctx.require("tasks.create")
        since_dt = datetime(1970, 1, 1)
        if since:
            try:
                since_dt = _naive(datetime.fromisoformat(since.strip().replace("Z", "+00:00")))
            except ValueError:
                raise Validation("صيغة since غير صالحة؛ استخدم ISO 8601 مثل 2026-01-01T00:00:00Z")
        stmt = select(Task).where(visible_tasks_filter(ctx), Task.updated_at > since_dt)
        if system:
            stmt = stmt.where(Task.id.in_(select(ExternalTaskLink.task_id).where(ExternalTaskLink.system == system)))
        rows = ctx.db.execute(stmt.order_by(Task.updated_at.asc(), Task.id.asc()).limit(limit + 1)).scalars().all()
        more = len(rows) > limit
        rows = rows[:limit]
        items = [task_event_payload(ctx.db, t) for t in rows]
        return 200, {"items": items, "count": len(items), "has_more": more,
                     "next_since": items[-1]["updated_at"] if items else (since or None), "server_time": iso(utcnow())}
    return _inbound(ctx, http, system=system or "any", operation="task.changes", idem=None,
                    payload={"since": since, "system": system, "limit": limit}, handler=handler)


@router.post("/v1/tasks/{task_id}/status")
def task_status(task_id: str, http: HttpRequest, raw: Any = Body(None), ctx: Ctx = Depends(get_ctx),
                idempotency_key: str | None = Header(None, alias="Idempotency-Key")):
    links = ctx.db.execute(select(ExternalTaskLink.system).where(ExternalTaskLink.task_id == task_id)).scalars().all()

    def handler():
        db = ctx.db
        ctx.require("tasks.create")
        data = _parse(StatusIn, raw)
        t = db.get(Task, task_id)
        if not t or not _task_visible(ctx, t.id):
            raise NotFound()
        now = utcnow()
        old = t.status
        if data.status != t.status:
            _apply_status(t, data.status, now)
        elif data.status not in TASK_STATUSES:
            raise Validation("حالة المهمة غير صالحة")
        if data.progress is not None:
            t.progress = data.progress
        if data.status == "blocked" and data.note:
            t.block_reason = data.note
        t.updated_at = now
        for lk in db.execute(select(ExternalTaskLink).where(ExternalTaskLink.task_id == t.id)).scalars():
            lk.last_synced_at = now
        summary = f"تحديث حالة المهمة {t.task_number} من نظام خارجي: {old} ← {t.status}"
        signals.activity(db, "task", t.id, "integration_status", summary, ctx.uid, request_id=t.request_id, task_id=t.id,
                         old={"status": old}, new={"status": t.status}, reason=data.note)
        if t.request_id:
            signals.activity(db, "request", t.request_id, "task_status_synced", summary, ctx.uid, request_id=t.request_id,
                             task_id=t.id)
        payload = task_event_payload(db, t, source="integration")
        signals.emit(db, "task.updated", payload)
        ctx.audit("integration.task_status", "task", t.id, old={"status": old}, new={"status": t.status},
                  reason=data.note)
        return 200, {"task": payload, "previous_status": old}
    return _inbound(ctx, http, system=links[0] if links else "api", operation="task.status", idem=idempotency_key,
                    payload=raw, handler=handler, require_idem=True)
