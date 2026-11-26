"""My notifications: list (paged, unread filter), unread count, mark read, preferences per event type.

Every endpoint works on the caller's own notifications only. E-mail delivery of a
notification happens only when an SMTP server is configured (EIMS_SMTP_HOST); the
preference can be stored beforehand but nothing is sent until then.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import func, select, update

from ..config import settings
from ..core.context import Ctx, get_ctx
from ..core.errors import NotFound, Validation
from ..core.signals import NOTIFICATION_EVENTS
from ..models import Notification, NotificationPreference, utcnow
from .common import Page, iso

router = APIRouter(prefix="/notifications", tags=["notifications"])

EMAIL_NOTE_OFF = "لم يتم ضبط خادم البريد الإلكتروني (SMTP) بعد؛ تُحفظ تفضيلات البريد ولكن لن تُرسل أي رسائل حتى يتم ضبطه."
EMAIL_NOTE_ON = "خادم البريد مضبوط؛ تُرسل رسائل البريد للأحداث المفعّلة إذا كان لحسابك بريد إلكتروني مسجل."


def _n(n: Notification) -> dict:
    return {"id": n.id, "event_type": n.event_type, "event_label": NOTIFICATION_EVENTS.get(n.event_type),
            "title": n.title, "body": n.body, "link": n.link, "entity_type": n.entity_type, "entity_id": n.entity_id,
            "priority": n.priority, "is_read": n.is_read, "read_at": iso(n.read_at), "created_at": iso(n.created_at)}


def _unread(ctx: Ctx) -> int:
    return ctx.db.execute(select(func.count()).select_from(Notification).where(
        Notification.user_id == ctx.uid, Notification.is_read.is_(False))).scalar() or 0


def _email_info(ctx: Ctx) -> dict:
    configured = bool(settings.smtp_host)
    return {"email_configured": configured, "user_has_email": bool(ctx.user and ctx.user.email),
            "email_note": EMAIL_NOTE_ON if configured else EMAIL_NOTE_OFF}


@router.get("")
def my_notifications(ctx: Ctx = Depends(get_ctx), page: Page = Depends(), unread: bool = False,
                     event_type: str | None = None):
    stmt = select(Notification).where(Notification.user_id == ctx.uid)
    if unread:
        stmt = stmt.where(Notification.is_read.is_(False))
    if event_type:
        stmt = stmt.where(Notification.event_type == event_type)
    rows, total = page.apply(ctx.db, stmt.order_by(Notification.created_at.desc(), Notification.id.desc()))
    out = page.wrap([_n(r[0]) for r in rows], total)
    out["unread"] = _unread(ctx)
    return out


@router.get("/unread-count")
def unread_count(ctx: Ctx = Depends(get_ctx)):
    return {"unread": _unread(ctx)}


@router.post("/{nid}/read")
def mark_read(nid: str, ctx: Ctx = Depends(get_ctx)):
    n = ctx.db.get(Notification, nid)
    if not n or n.user_id != ctx.uid:
        raise NotFound()
    if not n.is_read:
        n.is_read, n.read_at = True, utcnow()
        ctx.audit("notification.read", "notification", n.id)
        ctx.commit()
    return {"ok": True, "unread": _unread(ctx)}


@router.post("/read-all")
def mark_all_read(ctx: Ctx = Depends(get_ctx)):
    res = ctx.db.execute(update(Notification).where(Notification.user_id == ctx.uid, Notification.is_read.is_(False))
                         .values(is_read=True, read_at=utcnow()))
    n = res.rowcount or 0
    if n:
        ctx.audit("notification.read_all", "user", ctx.uid, new={"count": n})
    ctx.commit()
    return {"ok": True, "marked": n, "unread": 0}


def _prefs(ctx: Ctx) -> list[dict]:
    rows = {p.event_type: p for p in ctx.db.execute(select(NotificationPreference).where(
        NotificationPreference.user_id == ctx.uid)).scalars()}
    out = []
    for code, label in NOTIFICATION_EVENTS.items():
        p = rows.get(code)
        out.append({"event_type": code, "label": label, "in_app": True if p is None else bool(p.in_app),
                    "email": False if p is None else bool(p.email)})
    return out


@router.get("/preferences")
def get_preferences(ctx: Ctx = Depends(get_ctx)):
    return {"items": _prefs(ctx), **_email_info(ctx)}


class PrefItem(BaseModel):
    event_type: str = Field(max_length=48)
    in_app: bool = True
    email: bool = False


class PrefsIn(BaseModel):
    items: list[PrefItem] = Field(max_length=100)


@router.put("/preferences")
def put_preferences(body: PrefsIn, ctx: Ctx = Depends(get_ctx)):
    unknown = [i.event_type for i in body.items if i.event_type not in NOTIFICATION_EVENTS]
    if unknown:
        raise Validation("أنواع أحداث غير معروفة: " + "، ".join(unknown))
    db = ctx.db
    existing = {p.event_type: p for p in db.execute(select(NotificationPreference).where(
        NotificationPreference.user_id == ctx.uid)).scalars()}
    changes = {}
    for i in body.items:
        p = existing.get(i.event_type)
        if p is None:
            p = NotificationPreference(user_id=ctx.uid, event_type=i.event_type)
            db.add(p)
            existing[i.event_type] = p
        if p.in_app != i.in_app or p.email != i.email or p.id is None:
            changes[i.event_type] = {"in_app": i.in_app, "email": i.email}
        p.in_app, p.email = i.in_app, i.email
    if changes:
        ctx.audit("notification.preferences_update", "user", ctx.uid, new=changes)
    ctx.commit()
    return {"items": _prefs(ctx), **_email_info(ctx)}
