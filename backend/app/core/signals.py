"""Activity timeline, notifications (in-app + e-mail outbox) and integration events.

All three write inside the caller's transaction so they commit or roll back
together with the business change (transactional outbox).
"""
from __future__ import annotations

from typing import Iterable

from sqlalchemy import select

from ..config import settings
from ..models import (ActivityEvent, EmailOutbox, Notification, NotificationPreference, User, WebhookDelivery,
                      WebhookSubscription, new_id, utcnow)

# event_type -> default label (Arabic) used for preference screens
NOTIFICATION_EVENTS = {
    "task.assigned": "إسناد مهمة جديدة",
    "request.created": "طلب جديد",
    "request.submitted": "تقديم طلب",
    "review.required": "مطلوب مراجعة",
    "approval.required": "مطلوب اعتماد",
    "request.returned": "إعادة للتعديل",
    "request.rejected": "رفض",
    "deadline.approaching": "اقتراب موعد نهائي",
    "task.overdue": "مهمة متأخرة",
    "task.status": "تحديث حالة مهمة أسندتها",
    "letter.incoming": "خطاب وارد جديد",
    "letter.outgoing": "خطاب صادر جديد",
    "letter.issued": "إصدار خطاب",
    "dispatch.failed": "فشل الإرسال",
    "delivery.confirmed": "تأكيد التسليم",
    "archive.completed": "اكتمال الأرشفة",
    "access.submitted": "طلب وصول جديد",
    "access.approved": "الموافقة على طلب وصول",
    "access.rejected": "رفض طلب وصول",
    "access.expiring": "قرب انتهاء صلاحية وصول",
    "request.closed": "إغلاق طلب",
    "escalation": "تصعيد",
    "comms.received": "مراسلة داخلية جديدة",
    "security.alert": "تنبيه أمني",
    "hr.leave": "طلبات الإجازات",
    "report.scheduled": "التقارير المجدولة",
}


def activity(db, entity_type: str, entity_id: str, action: str, summary: str, actor_id: str | None = None, *,
             request_id: str | None = None, old=None, new=None, reason: str | None = None,
             stage_key: str | None = None, task_id: str | None = None) -> ActivityEvent:
    ev = ActivityEvent(entity_type=entity_type, entity_id=entity_id, request_id=request_id, actor_id=actor_id,
                       action=action, summary=summary[:500], old_value=old, new_value=new, reason=reason,
                       stage_key=stage_key, task_id=task_id)
    db.add(ev)
    return ev


def notify(db, user_ids: Iterable[str | None], event_type: str, title: str, body: str | None = None, *,
           link: str | None = None, entity_type: str | None = None, entity_id: str | None = None,
           priority: str = "normal", exclude: str | None = None) -> int:
    ids = {u for u in user_ids if u and u != exclude}
    if not ids:
        return 0
    prefs = {p.user_id: p for p in db.execute(select(NotificationPreference).where(
        NotificationPreference.user_id.in_(ids), NotificationPreference.event_type == event_type)).scalars()}
    n = 0
    for uid in ids:
        pref = prefs.get(uid)
        if pref is None or pref.in_app:
            db.add(Notification(user_id=uid, event_type=event_type, title=title[:300], body=body, link=link,
                                entity_type=entity_type, entity_id=entity_id, priority=priority))
            n += 1
        if pref is not None and pref.email:
            u = db.get(User, uid)
            if u and u.email:
                db.add(EmailOutbox(to_address=u.email, subject=title[:300],
                                   body=(body or "") + (f"\n\n{settings.public_base_url}/#{link}" if link else ""),
                                   purpose="notification", related_id=entity_id,
                                   status="queued" if settings.smtp_host else "not_configured"))
    return n


def emit(db, event_type: str, payload: dict) -> str:
    """Queue a domain event for every active webhook subscribed to it."""
    event_id = new_id()
    subs = db.execute(select(WebhookSubscription).where(WebhookSubscription.is_active.is_(True))).scalars().all()
    for s in subs:
        evs = s.events or []
        if "*" in evs or event_type in evs or any(e.endswith(".*") and event_type.startswith(e[:-1]) for e in evs):
            db.add(WebhookDelivery(subscription_id=s.id, event_id=event_id, event_type=event_type,
                                   payload={"id": event_id, "type": event_type, "occurred_at": utcnow().isoformat() + "Z",
                                            "api_version": "v1", "data": payload},
                                   status="pending", next_attempt_at=utcnow()))
    return event_id
