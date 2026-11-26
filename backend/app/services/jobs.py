"""Scheduled jobs: deadlines & escalation, temporary access expiry, access-request escalation.

(Webhook delivery, e-mail sending and backups are registered from their own modules.)
"""
from __future__ import annotations

from datetime import timedelta

from sqlalchemy import select

from ..core import signals
from ..core.context import OrgTree
from ..db import SessionLocal
from ..models import (AccessRequest, Document, DocumentAccessGrant, Request, Role, Task, TaskAssignee, User, UserRole,
                      WorkflowInstanceStage, utcnow)
from .scheduler import job


def _escalation_targets(db, unit_id: str | None) -> list[str]:
    from .workflow import _unit_manager_users
    users = _unit_manager_users(db, OrgTree(db), unit_id)
    if users:
        return users
    role = db.execute(select(Role).where(Role.code == "executive_director")).scalar_one_or_none()
    if role:
        return list(db.execute(select(UserRole.user_id).where(UserRole.role_id == role.id)).scalars())
    return []


@job("deadlines_and_escalation")
def deadlines_and_escalation() -> dict:
    from .settings_reader import setting
    db = SessionLocal()
    try:
        now = utcnow()
        remind_h = int(setting(db, "deadline_reminder_hours") or 24)
        reminded = escalated = 0
        open_tasks = db.execute(select(Task).where(Task.status.notin_(("completed", "cancelled", "draft")),
                                                   Task.due_at.is_not(None))).scalars().all()
        for t in open_tasks:
            assignees = list(db.execute(select(TaskAssignee.user_id).where(TaskAssignee.task_id == t.id, TaskAssignee.is_active.is_(True))).scalars())
            link = f"/requests/{t.request_id}" if t.request_id else f"/tasks/{t.id}"
            if t.due_at > now and t.due_at - now <= timedelta(hours=remind_h) and not t.reminder_sent_at:
                signals.notify(db, assignees, "deadline.approaching", f"اقتراب موعد: {t.title}", f"الموعد النهائي {t.due_at:%Y-%m-%d %H:%M} UTC",
                               link=link, entity_type="task", entity_id=t.id)
                t.reminder_sent_at = now
                reminded += 1
            if t.due_at <= now:
                overdue_h = (now - t.due_at).total_seconds() / 3600
                level = 1 if overdue_h < 24 else 2
                if t.escalation_level < level:
                    t.escalation_level, t.last_escalated_at = level, now
                    signals.notify(db, assignees, "task.overdue", f"مهمة متأخرة: {t.title}", None, link=link,
                                   entity_type="task", entity_id=t.id, priority="high")
                    targets = _escalation_targets(db, t.department_id)
                    if level == 2:
                        role = db.execute(select(Role).where(Role.code == "executive_director")).scalar_one_or_none()
                        if role:
                            targets += list(db.execute(select(UserRole.user_id).where(UserRole.role_id == role.id)).scalars())
                    signals.notify(db, targets, "escalation", f"تصعيد (مستوى {level}): {t.title}",
                                   f"متأخرة منذ {int(overdue_h)} ساعة", link=link, entity_type="task", entity_id=t.id,
                                   priority="high", exclude=None)
                    if t.request_id:
                        signals.activity(db, "request", t.request_id, "escalated", f"تصعيد تلقائي (مستوى {level}) للمهمة {t.task_number}",
                                         None, request_id=t.request_id, task_id=t.id)
                    stage = db.get(WorkflowInstanceStage, t.stage_instance_id) if t.stage_instance_id else None
                    if stage:
                        stage.escalation_level = level
                    escalated += 1
        db.commit()
        return {"reminded": reminded, "escalated": escalated}
    finally:
        db.close()


@job("temporary_access_expiry")
def temporary_access_expiry() -> dict:
    db = SessionLocal()
    try:
        now = utcnow()
        expired = warned = 0
        for g in db.execute(select(DocumentAccessGrant).where(DocumentAccessGrant.revoked_at.is_(None),
                                                              DocumentAccessGrant.expires_at.is_not(None))).scalars():
            doc = db.get(Document, g.document_id)
            if g.expires_at <= now:
                if g.source == "access_request" and g.source_id:
                    ar = db.get(AccessRequest, g.source_id)
                    if ar and ar.status == "approved":
                        ar.status = "expired"
                        expired += 1
                        if g.grantee_type == "user":
                            signals.notify(db, [g.grantee_id], "access.expiring", f"انتهت صلاحية وصولك المؤقت إلى {doc.doc_code}",
                                           None, link=f"/documents/{doc.id}", entity_type="document", entity_id=doc.id)
            elif not g.expiry_notified and g.expires_at - now <= timedelta(hours=24) and g.grantee_type == "user":
                signals.notify(db, [g.grantee_id], "access.expiring", f"تنتهي صلاحية وصولك إلى {doc.doc_code} خلال 24 ساعة",
                               None, link=f"/documents/{doc.id}", entity_type="document", entity_id=doc.id)
                g.expiry_notified = True
                warned += 1
        db.commit()
        return {"expired": expired, "warned": warned}
    finally:
        db.close()


@job("access_request_escalation")
def access_request_escalation() -> dict:
    from .settings_reader import setting
    db = SessionLocal()
    try:
        hours = int(setting(db, "access_request_escalation_hours") or 48)
        now = utcnow()
        n = 0
        for ar in db.execute(select(AccessRequest).where(AccessRequest.status == "pending", AccessRequest.escalation_level == 0)).scalars():
            if now - ar.created_at >= timedelta(hours=hours):
                doc = db.get(Document, ar.document_id)
                targets = _escalation_targets(db, doc.department_id if doc else None)
                signals.notify(db, targets, "escalation", f"طلب وصول متأخر: {ar.request_no}", f"بانتظار القرار منذ أكثر من {hours} ساعة",
                               link="/access-requests", entity_type="access_request", entity_id=ar.id, priority="high")
                ar.escalation_level, ar.escalated_at = 1, now
                n += 1
        db.commit()
        return {"escalated": n}
    finally:
        db.close()


_ = (Request, User)
from . import backup, delivery_jobs, ocr, report_jobs  # noqa: E402,F401  (register their jobs)
