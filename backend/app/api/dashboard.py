"""Role-aware dashboard.

Widgets are chosen from the caller's *permissions* (never role names) and every
number is computed inside the caller's scope (visible documents / requests / tasks,
units from ctx.units_for).
"""
from __future__ import annotations

from datetime import datetime, time, timedelta

from fastapi import APIRouter, Depends
from sqlalchemy import and_, func, or_, select, true

from ..config import settings
from ..core.context import Ctx, get_ctx
from ..models import (AccessRequest, ActivityEvent, ApiClient, AuditLog, Document, Employee,
                      Letter, OrgUnit, Request, Role, SecurityEvent, Task, TaskAssignee, User, WebhookDelivery,
                      WebhookSubscription, WorkflowInstanceStage, utcnow)
from ..services import doc_access
from ..services.requests import visible_requests_filter
from .common import iso, level_map, unit_names, user_names
from .reports import OPEN_REQ, OPEN_TASK, STATUS_AR

router = APIRouter(tags=["dashboard"])


def _count(db, stmt) -> int:
    return db.execute(select(func.count()).select_from(stmt.order_by(None).subquery())).scalar() or 0


def _week_start(now: datetime) -> datetime:
    # Working week in Egypt starts on Saturday (weekday 5).
    days = (now.weekday() - 5) % 7
    return datetime.combine((now - timedelta(days=days)).date(), time.min)


def _task_brief(t: Task, now: datetime) -> dict:
    return {"id": t.id, "task_number": t.task_number, "title": t.title, "status": t.status,
            "status_label": STATUS_AR.get(t.status, t.status), "priority": t.priority, "due_at": iso(t.due_at),
            "overdue": bool(t.due_at and t.due_at < now and t.status in OPEN_TASK), "request_id": t.request_id,
            "link": f"/tasks/{t.id}"}


# -------------------------------------------------------------- personal ---
def _my_tasks(ctx: Ctx, now: datetime) -> dict:
    db, uid = ctx.db, ctx.uid
    active = select(TaskAssignee.task_id).where(TaskAssignee.user_id == uid, TaskAssignee.is_active.is_(True))
    ever = select(TaskAssignee.task_id).where(TaskAssignee.user_id == uid)
    reviewer = select(TaskAssignee.task_id).where(TaskAssignee.user_id == uid, TaskAssignee.is_active.is_(True),
                                                 TaskAssignee.role == "reviewer")
    delegated = select(TaskAssignee.task_id).where(TaskAssignee.delegated_from_user_id == uid,
                                                  TaskAssignee.is_active.is_(True))
    mine = select(Task.id).where(Task.id.in_(active))
    week = _week_start(now)
    counts = {
        "new": _count(db, mine.where(Task.status.in_(("pending", "assigned")))),
        "in_progress": _count(db, mine.where(Task.status == "in_progress")),
        "overdue": _count(db, mine.where(Task.status.in_(OPEN_TASK), Task.due_at.is_not(None), Task.due_at < now)),
        "awaiting_my_review": _count(db, select(Task.id).where(Task.status == "under_review", or_(
            Task.id.in_(reviewer), and_(Task.created_by == uid, Task.id.notin_(active))))),
        "completed_this_week": _count(db, select(Task.id).where(Task.id.in_(ever), Task.status == "completed",
                                                                 Task.completed_at >= week)),
        "returned_to_me": _count(db, mine.where(Task.status == "returned")),
        "delegated_by_me": _count(db, select(Task.id).where(Task.id.in_(delegated), Task.status.in_(OPEN_TASK))),
    }
    items = db.execute(select(Task).where(Task.id.in_(active), Task.status.in_(OPEN_TASK))
                       .order_by(Task.due_at.is_(None), Task.due_at.asc(), Task.created_at.desc()).limit(8)).scalars().all()
    return {"counts": counts, "week_start": iso(week), "items": [_task_brief(t, now) for t in items]}


def _my_requests(ctx: Ctx) -> dict:
    db = ctx.db
    rows = db.execute(select(Request.status, func.count()).where(Request.owner_user_id == ctx.uid)
                      .group_by(Request.status)).all()
    recent = db.execute(select(Request).where(Request.owner_user_id == ctx.uid)
                        .order_by(Request.updated_at.desc()).limit(5)).scalars().all()
    return {
        "by_status": [{"status": s, "label": STATUS_AR.get(s, s), "count": int(n)} for s, n in rows],
        "total": sum(int(n) for _, n in rows),
        "recent": [{"id": r.id, "request_number": r.request_number, "title": r.title, "status": r.status,
                    "status_label": STATUS_AR.get(r.status, r.status), "updated_at": iso(r.updated_at),
                    "link": f"/requests/{r.id}"} for r in recent],
    }


def _stage_items(db, stmt, now: datetime) -> list[dict]:
    rows = db.execute(stmt.order_by(WorkflowInstanceStage.due_at.is_(None), WorkflowInstanceStage.due_at.asc()).limit(10)).all()
    return [{"stage_id": s.id, "stage": s.name_ar, "kind": s.kind, "request_id": s.request_id, "request_number": num,
             "request_title": title, "started_at": iso(s.started_at), "due_at": iso(s.due_at),
             "overdue": bool(s.due_at and s.due_at < now), "link": f"/requests/{s.request_id}"} for s, num, title in rows]


def _pending_actions(ctx: Ctx, now: datetime) -> dict:
    db = ctx.db
    base = select(WorkflowInstanceStage, Request.request_number, Request.title).join(
        Request, Request.id == WorkflowInstanceStage.request_id).where(
        WorkflowInstanceStage.assigned_user_id == ctx.uid, WorkflowInstanceStage.status == "active")
    stage_count = _count(db, select(WorkflowInstanceStage.id).where(WorkflowInstanceStage.assigned_user_id == ctx.uid,
                                                                    WorkflowInstanceStage.status == "active"))
    ars = db.execute(select(AccessRequest, Document).join(Document, Document.id == AccessRequest.document_id).where(
        AccessRequest.reviewer_user_id == ctx.uid, AccessRequest.status.in_(("pending", "info_requested")))
        .order_by(AccessRequest.created_at.asc())).all()
    levels = level_map(db)
    names = user_names(db, [a.requester_id for a, _ in ars])
    access_items = []
    for a, d in ars[:10]:
        visible = doc_access.evaluate(ctx, d, "view_metadata", levels).allowed
        access_items.append({"id": a.id, "request_no": a.request_no, "status": a.status, "requester": names.get(a.requester_id),
                             "document": {"id": d.id, "doc_code": d.doc_code} if visible else None,
                             "actions": a.actions or [], "created_at": iso(a.created_at), "link": "/access-requests"})
    return {"workflow_stages": {"count": stage_count, "items": _stage_items(db, base, now)},
            "access_requests": {"count": len(ars), "items": access_items}}


def _recent_activity(ctx: Ctx) -> list[dict]:
    db, uid = ctx.db, ctx.uid
    my_reqs = select(Request.id).where(or_(Request.owner_user_id == uid, Request.created_by == uid))
    my_tasks = select(TaskAssignee.task_id).where(TaskAssignee.user_id == uid)
    rows = db.execute(select(ActivityEvent).where(or_(
        ActivityEvent.actor_id == uid, ActivityEvent.request_id.in_(my_reqs), ActivityEvent.task_id.in_(my_tasks)))
        .order_by(ActivityEvent.created_at.desc()).limit(15)).scalars().all()
    names = user_names(db, [e.actor_id for e in rows])
    links = {"request": "/requests/{}", "task": "/tasks/{}", "document": "/documents/{}", "letter": "/letters/{}",
             "communication": "/comms/{}"}
    out = []
    for e in rows:
        link = links[e.entity_type].format(e.entity_id) if e.entity_type in links else (
            f"/requests/{e.request_id}" if e.request_id else None)
        out.append({"id": e.id, "entity_type": e.entity_type, "entity_id": e.entity_id, "action": e.action,
                    "summary": e.summary, "actor": names.get(e.actor_id), "at": iso(e.created_at), "link": link})
    return out


# ----------------------------------------------------------- permissioned ---
def _archive(ctx: Ctx, now: datetime) -> dict:
    db = ctx.db
    vis = doc_access.visible_filter(ctx)
    today = datetime.combine(now.date(), time.min)
    month = datetime.combine(now.date().replace(day=1), time.min)
    letters = select(Letter.id).join(Document, Document.id == Letter.document_id).where(vis, Document.status != "disposed")

    def lc(*c) -> int:
        return _count(db, letters.where(*c))

    conf = [lv.id for lv in level_map(db).values() if lv.rank >= 3]
    return {
        "incoming_today": lc(Letter.direction == "incoming", Letter.registered_at >= today),
        "incoming_month": lc(Letter.direction == "incoming", Letter.registered_at >= month),
        "outgoing_today": lc(Letter.direction == "outgoing", Letter.issue_date >= today),
        "outgoing_month": lc(Letter.direction == "outgoing", Letter.issue_date >= month),
        "incoming_awaiting_routing": lc(Letter.direction == "incoming", Letter.status == "registered"),
        "outgoing_awaiting_issuance": lc(Letter.direction == "outgoing", Letter.status == "approved"),
        "pending_archiving": lc(Letter.archive_status != "archived",
                                Letter.status.in_(("completed", "issued", "dispatched", "delivered"))),
        "confidential_documents": _count(db, select(Document.id).where(vis, Document.status != "disposed",
                                                                       Document.confidentiality_level_id.in_(conf))) if conf else 0,
        "open_access_requests": _count(db, select(AccessRequest.id).join(Document, Document.id == AccessRequest.document_id)
                                       .where(vis, AccessRequest.status.in_(("pending", "info_requested")))),
    }


def _executive(ctx: Ctx, now: datetime) -> dict:
    db = ctx.db
    vreq = visible_requests_filter(ctx)
    base = select(WorkflowInstanceStage, Request.request_number, Request.title).join(
        Request, Request.id == WorkflowInstanceStage.request_id).where(
        WorkflowInstanceStage.assigned_user_id == ctx.uid, WorkflowInstanceStage.status == "active",
        WorkflowInstanceStage.kind == "executive_approval")
    by_dept = db.execute(select(Request.department_id, func.count()).where(vreq, Request.status.in_(OPEN_REQ))
                         .group_by(Request.department_id)).all()
    names = unit_names(db, [d for d, _ in by_dept])
    delayed_q = select(Request).where(vreq, Request.status.in_(OPEN_REQ), Request.deadline.is_not(None), Request.deadline < now)
    delayed = db.execute(delayed_q.order_by(Request.deadline.asc()).limit(8)).scalars().all()
    late_stages = _count(db, select(WorkflowInstanceStage.id).join(Request, Request.id == WorkflowInstanceStage.request_id).where(
        vreq, WorkflowInstanceStage.status == "active", WorkflowInstanceStage.due_at.is_not(None),
        WorkflowInstanceStage.due_at < now))
    return {
        "pending_executive_approvals": {"count": _count(db, base),
                                        "items": _stage_items(db, base, now)},
        "requests_by_department": sorted([{"id": d, "name": names.get(d) or "غير محدد", "count": int(n)} for d, n in by_dept],
                                         key=lambda r: -r["count"]),
        "delayed_processes": {"requests": _count(db, delayed_q), "stages": late_stages,
                              "items": [{"id": r.id, "request_number": r.request_number, "title": r.title,
                                         "deadline": iso(r.deadline), "department": names.get(r.department_id),
                                         "link": f"/requests/{r.id}"} for r in delayed]},
    }


def _department(ctx: Ctx, now: datetime) -> dict:
    db = ctx.db
    units = ctx.units_for("tasks.view_department")
    scope = true() if units is None else Task.department_id.in_(units)
    open_q = select(Task.id).where(scope, Task.status.in_(OPEN_TASK))
    rows = db.execute(select(TaskAssignee.user_id, Task.due_at).join(Task, Task.id == TaskAssignee.task_id).where(
        scope, Task.status.in_(OPEN_TASK), TaskAssignee.is_active.is_(True), TaskAssignee.role != "reviewer")).all()
    load: dict[str, dict] = {}
    for uid, due in rows:
        w = load.setdefault(uid, {"open": 0, "overdue": 0})
        w["open"] += 1
        w["overdue"] += bool(due and due < now)
    names = user_names(db, list(load))
    by_status = db.execute(select(Task.status, func.count()).where(scope, Task.status != "draft").group_by(Task.status)).all()
    return {
        "scope": "all" if units is None else "units",
        "units": None if units is None else [{"id": u, "name": n} for u, n in unit_names(db, units).items()],
        "open_tasks": _count(db, open_q),
        "overdue_tasks": _count(db, open_q.where(Task.due_at.is_not(None), Task.due_at < now)),
        "by_status": [{"status": s, "label": STATUS_AR.get(s, s), "count": int(n)} for s, n in by_status],
        "workload_per_employee": sorted([{"user_id": u, "name": names.get(u) or "—", **v} for u, v in load.items()],
                                        key=lambda r: (-r["open"], -r["overdue"]))[:15],
    }


def _admin(ctx: Ctx, now: datetime) -> dict:
    db = ctx.db
    out: dict = {}
    if ctx.can_any_scope("users.view"):
        units = ctx.units_for("users.view")
        uq = select(User.id)
        if units is not None:
            uq = uq.join(Employee, Employee.id == User.employee_id).where(Employee.primary_org_unit_id.in_(units))
        out["users"] = {
            "total": _count(db, uq.where(User.is_service_account.is_(False))),
            "active": _count(db, uq.where(User.is_service_account.is_(False), User.status == "active")),
            "suspended_or_inactive": _count(db, uq.where(User.is_service_account.is_(False),
                                                         User.status.in_(("inactive", "suspended")))),
            "service_accounts": _count(db, uq.where(User.is_service_account.is_(True))),
            "roles": db.execute(select(func.count()).select_from(Role)).scalar() or 0,
            "departments": db.execute(select(func.count()).select_from(OrgUnit).where(OrgUnit.status != "archived")).scalar() or 0,
        }
    if ctx.can_any_scope("security.events"):
        sev = db.execute(select(SecurityEvent.severity, func.count()).where(SecurityEvent.status != "resolved")
                         .group_by(SecurityEvent.severity)).all()
        recent = db.execute(select(SecurityEvent).where(SecurityEvent.status != "resolved")
                            .order_by(SecurityEvent.created_at.desc()).limit(5)).scalars().all()
        out["security_alerts"] = {"open": sum(int(n) for _, n in sev), "by_severity": {s: int(n) for s, n in sev},
                                  "recent": [{"id": e.id, "event_type": e.event_type, "severity": e.severity,
                                              "status": e.status, "created_at": iso(e.created_at)} for e in recent]}
    if ctx.can_any_scope("audit.view"):
        recent = db.execute(select(AuditLog).order_by(AuditLog.seq.desc()).limit(10)).scalars().all()
        out["recent_audit"] = [{"seq": e.seq, "action": e.action, "actor": e.actor_label, "result": e.result,
                                "target_type": e.target_type, "target_id": e.target_id, "at": iso(e.created_at)}
                               for e in recent]
    if ctx.can_any_scope("integration.manage") or ctx.can_any_scope("system.health"):
        from .integration import adapters_status
        dq = lambda *c: db.execute(select(func.count()).select_from(WebhookDelivery).where(*c)).scalar() or 0  # noqa: E731
        out["integrations"] = {
            "api_clients_active": db.execute(select(func.count()).select_from(ApiClient).where(ApiClient.is_active.is_(True))).scalar() or 0,
            "webhooks_active": db.execute(select(func.count()).select_from(WebhookSubscription)
                                          .where(WebhookSubscription.is_active.is_(True))).scalar() or 0,
            "deliveries": {"pending": dq(WebhookDelivery.status == "pending"), "failed": dq(WebhookDelivery.status == "failed"),
                           "dead": dq(WebhookDelivery.status == "dead")},
            "adapters": [{"service": a["service"], "status": a["status"]} for a in adapters_status(db)],
        }
    if ctx.can_any_scope("system.health"):
        from . import settings_api
        try:
            h = settings_api.health(ctx)
            out["system_health"] = {
                "database": h["database"], "storage": {"ok": h["storage"]["ok"], "free_gb": h["storage"]["free_gb"]},
                "scheduler": {"running": h["scheduler"]["running"], "last_run": h["scheduler"]["last_run"],
                              "errors": len(h["scheduler"]["errors"])},
                "email_configured": h["email"]["configured"], "last_backup": h["backup"],
                "environment": settings.env,
            }
        except Exception as e:  # pragma: no cover - health must not break the dashboard
            out["system_health"] = {"error": type(e).__name__}
    return out


@router.get("/dashboard")
def dashboard(ctx: Ctx = Depends(get_ctx)):
    now = utcnow()
    w: dict = {
        "my_tasks": _my_tasks(ctx, now),
        "my_requests": _my_requests(ctx),
        "pending_actions": _pending_actions(ctx, now),
        "recent_activity": _recent_activity(ctx),
    }
    if ctx.can_any_scope("letters.incoming.view"):
        w["archive"] = _archive(ctx, now)
    if ctx.can_any_scope("workflow.approve"):
        w["executive"] = _executive(ctx, now)
    if ctx.can_any_scope("tasks.view_department"):
        w["department"] = _department(ctx, now)
    admin = _admin(ctx, now)
    if admin:
        w["admin"] = admin
    u = ctx.user
    return {
        "user": {"id": u.id, "display_name": u.display_name, "username": u.username,
                 "units": [{"id": k, "name": v} for k, v in unit_names(ctx.db, ctx.own_unit_ids).items()]},
        "widgets": w, "available": list(w), "generated_at": iso(now),
    }

