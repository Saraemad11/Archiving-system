"""Task management: my tasks, department tasks, subtasks, dependencies, delegation, comments, attachments."""
from __future__ import annotations

from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, File, Form, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import and_, func, or_, select

from ..core import signals
from ..core.context import Ctx, get_ctx
from ..core.errors import Conflict, Forbidden, NotFound, Validation
from ..core.numbering import next_number
from ..models import (Comment, Document, DocumentType, Request, Task, TaskAssignee, TaskAttachment, TaskDependency, User,
                      WorkflowInstanceStage, utcnow)
from ..services import doc_access
from ..services import documents as doc_svc
from ..services import requests as req_svc
from ..services import workflow as wf
from .common import Page, iso, like, row, unit_names, user_names

router = APIRouter(prefix="/tasks", tags=["tasks"])
OPEN = ("draft", "pending", "assigned", "in_progress", "under_review", "blocked", "returned")


def _assignees(db, task_id: str, active: bool = True) -> list[str]:
    stmt = select(TaskAssignee.user_id).where(TaskAssignee.task_id == task_id)
    if active:
        stmt = stmt.where(TaskAssignee.is_active.is_(True))
    return list(db.execute(stmt).scalars())


def can_view(ctx: Ctx, t: Task) -> bool:
    if ctx.full_access or ctx.uid in _assignees(ctx.db, t.id, active=False) or t.created_by == ctx.uid:
        return True
    if t.department_id and ctx.can("tasks.view_department", t.department_id):
        return True
    if t.request_id:
        req = ctx.db.get(Request, t.request_id)
        return bool(req and req_svc.can_view_request(ctx, req))
    return False


def _can_manage(ctx: Ctx, t: Task) -> bool:
    if t.created_by == ctx.uid:
        return True
    if t.request_id:
        req = ctx.db.get(Request, t.request_id)
        if req and req.owner_user_id == ctx.uid and t.source == "manual":
            return True
    return bool(t.department_id and ctx.can("tasks.reassign", t.department_id)) or ctx.units_for("tasks.reassign") is None


def _load(ctx: Ctx, tid: str) -> Task:
    t = ctx.db.get(Task, tid)
    if not t or not can_view(ctx, t):
        if t:
            ctx.deny("task:view", "task", tid)
        raise NotFound()
    return t


def _brief(t: Task, users, units, assign_map) -> dict:
    now = utcnow()
    return {"id": t.id, "task_number": t.task_number, "title": t.title, "status": t.status, "priority": t.priority,
            "due_at": iso(t.due_at), "created_at": iso(t.created_at), "completed_at": iso(t.completed_at), "progress": t.progress,
            "overdue": bool(t.due_at and t.due_at < now and t.status in OPEN), "source": t.source, "request_id": t.request_id,
            "parent_task_id": t.parent_task_id, "stage_instance_id": t.stage_instance_id, "escalation_level": t.escalation_level,
            "department": {"id": t.department_id, "name": units.get(t.department_id)} if t.department_id else None,
            "assignees": [{"id": u, "name": users.get(u)} for u in assign_map.get(t.id, [])]}


@router.get("")
def list_tasks(ctx: Ctx = Depends(get_ctx), page: Page = Depends(), view: str = "mine", status: str | None = None,
               priority: str | None = None, q: str | None = None, unit_id: str | None = None, request_id: str | None = None):
    db = ctx.db
    now = utcnow()
    mine_active = select(TaskAssignee.task_id).where(TaskAssignee.user_id == ctx.uid, TaskAssignee.is_active.is_(True))
    stmt = select(Task)
    if view == "department":
        units = ctx.units_for("tasks.view_department")
        if units is not None and not units:
            raise Forbidden()
        if unit_id:
            if units is not None and unit_id not in units:
                raise Forbidden()
            stmt = stmt.where(Task.department_id.in_(ctx.org.subtree(unit_id)))
        elif units is not None:
            stmt = stmt.where(Task.department_id.in_(units))
    elif view == "delegated":
        stmt = stmt.where(Task.id.in_(select(TaskAssignee.task_id).where(TaskAssignee.delegated_from_user_id == ctx.uid)))
    elif view == "created":
        stmt = stmt.where(Task.created_by == ctx.uid)
    else:
        stmt = stmt.where(Task.id.in_(mine_active) if view != "completed" else Task.id.in_(
            select(TaskAssignee.task_id).where(TaskAssignee.user_id == ctx.uid)))
        if view == "new":
            stmt = stmt.where(Task.status.in_(("pending", "assigned")))
        elif view == "in_progress":
            stmt = stmt.where(Task.status == "in_progress")
        elif view == "overdue":
            stmt = stmt.where(Task.due_at < now, Task.status.in_(OPEN))
        elif view == "review":
            stmt = stmt.where(Task.stage_instance_id.in_(select(WorkflowInstanceStage.id).where(
                WorkflowInstanceStage.kind.in_(("review", "approval", "executive_approval")), WorkflowInstanceStage.status == "active")))
        elif view == "returned":
            stmt = stmt.where(Task.request_id.in_(select(WorkflowInstanceStage.request_id).where(WorkflowInstanceStage.status == "returned")),
                              Task.status.in_(OPEN))
        elif view == "completed":
            stmt = stmt.where(Task.status == "completed")
        else:
            stmt = stmt.where(Task.status.in_(OPEN))
    if status:
        stmt = stmt.where(Task.status.in_(status.split(",")))
    if priority:
        stmt = stmt.where(Task.priority == priority)
    if request_id:
        stmt = stmt.where(Task.request_id == request_id)
    if q:
        stmt = stmt.where(or_(Task.title.ilike(like(q)), Task.task_number.ilike(like(q))))
    rows, total = page.apply(db, stmt.order_by(Task.due_at.is_(None), Task.due_at, Task.created_at.desc()))
    tasks = [r[0] for r in rows]
    amap: dict[str, list] = {}
    for tid, uid in db.execute(select(TaskAssignee.task_id, TaskAssignee.user_id).where(
            TaskAssignee.task_id.in_([t.id for t in tasks]), TaskAssignee.is_active.is_(True))) if tasks else []:
        amap.setdefault(tid, []).append(uid)
    users = user_names(db, [u for lst in amap.values() for u in lst])
    units = unit_names(db, [t.department_id for t in tasks])
    reqs = {r.id: r for r in db.execute(select(Request).where(Request.id.in_([t.request_id for t in tasks if t.request_id]))).scalars()} if tasks else {}
    items = []
    for t in tasks:
        b = _brief(t, users, units, amap)
        r = reqs.get(t.request_id)
        b["request"] = {"id": r.id, "request_number": r.request_number, "title": r.title} if r else None
        items.append(b)
    return page.wrap(items, total)


@router.get("/counts")
def counts(ctx: Ctx = Depends(get_ctx)):
    db = ctx.db
    now = utcnow()
    mine = select(TaskAssignee.task_id).where(TaskAssignee.user_id == ctx.uid, TaskAssignee.is_active.is_(True))
    base = select(func.count()).select_from(Task).where(Task.id.in_(mine))
    return {
        "open": db.execute(base.where(Task.status.in_(OPEN))).scalar(),
        "new": db.execute(base.where(Task.status.in_(("pending", "assigned")))).scalar(),
        "in_progress": db.execute(base.where(Task.status == "in_progress")).scalar(),
        "overdue": db.execute(base.where(Task.due_at < now, Task.status.in_(OPEN))).scalar(),
        "completed_week": db.execute(select(func.count()).select_from(Task).where(
            Task.id.in_(select(TaskAssignee.task_id).where(TaskAssignee.user_id == ctx.uid)), Task.status == "completed",
            Task.completed_at >= now - timedelta(days=7))).scalar(),
    }


@router.get("/workload")
def workload(ctx: Ctx = Depends(get_ctx), unit_id: str | None = None):
    units = ctx.units_for("tasks.view_department")
    if units is not None and not units:
        raise Forbidden()
    scope = ctx.org.subtree(unit_id) if unit_id else units
    if unit_id and units is not None and unit_id not in units:
        raise Forbidden()
    now = utcnow()
    stmt = select(TaskAssignee.user_id, Task.status, Task.due_at).join(Task, Task.id == TaskAssignee.task_id).where(TaskAssignee.is_active.is_(True))
    if scope is not None:
        stmt = stmt.where(Task.department_id.in_(scope))
    agg: dict[str, dict] = {}
    for uid, st, due in ctx.db.execute(stmt):
        a = agg.setdefault(uid, {"open": 0, "overdue": 0, "in_progress": 0, "completed": 0})
        if st in OPEN:
            a["open"] += 1
            if due and due < now:
                a["overdue"] += 1
            if st == "in_progress":
                a["in_progress"] += 1
        elif st == "completed":
            a["completed"] += 1
    names = user_names(ctx.db, agg.keys())
    return sorted([{"user_id": u, "name": names.get(u), **v} for u, v in agg.items()], key=lambda x: -x["open"])


class TaskIn(BaseModel):
    title: str = Field(min_length=3, max_length=500)
    description: str | None = None
    request_id: str | None = None
    parent_task_id: str | None = None
    assignee_ids: list[str] = Field(min_length=1)
    due_at: datetime | None = None
    priority: str = Field(default="normal", pattern="^(low|normal|high|urgent)$")
    depends_on: list[str] = []
    department_id: str | None = None
    is_required: bool = True


@router.post("")
def create_task(body: TaskIn, ctx: Ctx = Depends(get_ctx)):
    db = ctx.db
    ctx.require("tasks.create")
    req = None
    if body.request_id:
        req = db.get(Request, body.request_id)
        if not req or not req_svc.can_view_request(ctx, req):
            raise NotFound("الطلب غير موجود")
        if req.status in ("closed", "cancelled", "rejected"):
            raise Conflict("لا يمكن إضافة مهام لطلب منتهٍ")
    parent = None
    if body.parent_task_id:
        parent = _load(ctx, body.parent_task_id)
        if req is None and parent.request_id:
            req = db.get(Request, parent.request_id)
    dept = body.department_id or (req.department_id if req else None) or (ctx.employee.primary_org_unit_id if ctx.employee else None)
    others = [u for u in body.assignee_ids if u != ctx.uid]
    if others and not (ctx.can("tasks.assign", dept) if dept else ctx.can_any_scope("tasks.assign")) and not (req and req.owner_user_id == ctx.uid):
        raise Forbidden("إسناد مهام لآخرين يتطلب صلاحية إسناد المهام في نطاق الإدارة أو ملكية الطلب")
    for u in body.assignee_ids:
        usr = db.get(User, u)
        if not usr or usr.status != "active":
            raise Validation("أحد المستخدمين المحددين غير متاح")
    t = Task(task_number=next_number(db, "TSK"), request_id=req.id if req else None, parent_task_id=parent.id if parent else None,
             title=body.title.strip(), description=body.description, status="assigned", priority=body.priority, department_id=dept,
             start_at=utcnow(), due_at=body.due_at, is_required=body.is_required, created_by=ctx.uid, source="manual")
    db.add(t)
    db.flush()
    for u in dict.fromkeys(body.assignee_ids):
        db.add(TaskAssignee(task_id=t.id, user_id=u, assigned_by=ctx.uid))
    for dep in body.depends_on:
        d = _load(ctx, dep)
        db.add(TaskDependency(task_id=t.id, depends_on_id=d.id))
    if req:
        signals.activity(db, "request", req.id, "task_created", f"إنشاء مهمة {t.task_number}: {t.title}", ctx.uid, request_id=req.id, task_id=t.id)
    signals.notify(db, body.assignee_ids, "task.assigned", f"مهمة جديدة: {t.title}", t.description, link=f"/tasks/{t.id}",
                   entity_type="task", entity_id=t.id, exclude=ctx.uid)
    signals.emit(db, "task.created", wf.task_payload(db, t))
    ctx.audit("task.create", "task", t.id, new={"assignees": body.assignee_ids, "request": t.request_id})
    ctx.commit()
    return {"id": t.id, "task_number": t.task_number}


@router.get("/{tid}")
def get_task(tid: str, ctx: Ctx = Depends(get_ctx)):
    db = ctx.db
    t = _load(ctx, tid)
    ta = list(db.execute(select(TaskAssignee).where(TaskAssignee.task_id == t.id).order_by(TaskAssignee.assigned_at)).scalars())
    subs = list(db.execute(select(Task).where(Task.parent_task_id == t.id)).scalars())
    deps = db.execute(select(Task).join(TaskDependency, TaskDependency.depends_on_id == Task.id).where(TaskDependency.task_id == t.id)).scalars().all()
    comments = list(db.execute(select(Comment).where(Comment.entity_type == "task", Comment.entity_id == t.id).order_by(Comment.created_at)).scalars())
    atts = db.execute(select(Document).join(TaskAttachment, TaskAttachment.document_id == Document.id).where(TaskAttachment.task_id == t.id)).scalars().all()
    users = user_names(db, [a.user_id for a in ta] + [a.delegated_from_user_id for a in ta] + [c.author_id for c in comments] + [t.created_by])
    units = unit_names(db, [t.department_id])
    req = db.get(Request, t.request_id) if t.request_id else None
    stage = db.get(WorkflowInstanceStage, t.stage_instance_id) if t.stage_instance_id else None
    active = [a.user_id for a in ta if a.is_active]
    amap = {t.id: active}
    out = _brief(t, users, units, amap)
    out.update({
        "description": t.description, "delay_reason": t.delay_reason, "block_reason": t.block_reason, "created_by": users.get(t.created_by),
        "is_required": t.is_required, "start_at": iso(t.start_at),
        "assignment_history": [{"user": users.get(a.user_id), "role": a.role, "active": a.is_active, "from": users.get(a.delegated_from_user_id),
                                "assigned_at": iso(a.assigned_at), "ended_at": iso(a.ended_at)} for a in ta],
        "subtasks": [{"id": s.id, "task_number": s.task_number, "title": s.title, "status": s.status} for s in subs],
        "dependencies": [{"id": d.id, "task_number": d.task_number, "title": d.title, "status": d.status} for d in deps],
        "comments": [{"id": c.id, "author": users.get(c.author_id), "body": c.body, "at": iso(c.created_at)} for c in comments],
        "attachments": [{"id": d.id, "doc_code": d.doc_code, "title": d.title} for d in atts if doc_access.evaluate(ctx, d, "view_metadata").allowed],
        "request": {"id": req.id, "request_number": req.request_number, "title": req.title, "status": req.status} if req else None,
        "stage": {"id": stage.id, "name_ar": stage.name_ar, "kind": stage.kind, "status": stage.status,
                  "decisions": list(wf.DECISIONS.get(stage.kind, ())) if stage.status == "active" and ctx.uid in active else []} if stage else None,
        "can": {"update": ctx.uid in active or _can_manage(ctx, t), "manage": _can_manage(ctx, t), "delegate": ctx.uid in active and t.status in OPEN},
    })
    return out


class TaskUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=3, max_length=500)
    description: str | None = None
    due_at: datetime | None = None
    priority: str | None = Field(default=None, pattern="^(low|normal|high|urgent)$")
    progress: int | None = Field(default=None, ge=0, le=100)


@router.patch("/{tid}")
def update_task(tid: str, body: TaskUpdate, ctx: Ctx = Depends(get_ctx)):
    t = _load(ctx, tid)
    data = body.model_dump(exclude_unset=True)
    is_assignee = ctx.uid in _assignees(ctx.db, t.id)
    if set(data) - {"progress"} and not _can_manage(ctx, t):
        raise Forbidden("تعديل بيانات المهمة متاح لمنشئها أو مدير الإدارة")
    if "progress" in data and not (is_assignee or _can_manage(ctx, t)):
        raise Forbidden()
    if t.source == "workflow" and "due_at" in data and not _can_manage(ctx, t):
        raise Forbidden()
    old = {k: iso(getattr(t, k)) for k in data}
    for k, v in data.items():
        setattr(t, k, v)
    if t.request_id:
        signals.activity(ctx.db, "request", t.request_id, "task_updated", f"تحديث المهمة {t.task_number}", ctx.uid,
                         request_id=t.request_id, task_id=t.id, old=old, new={k: iso(v) for k, v in data.items()})
    signals.emit(ctx.db, "task.updated", wf.task_payload(ctx.db, t))
    ctx.audit("task.update", "task", t.id, old=old, new={k: iso(v) for k, v in data.items()})
    ctx.commit()
    return {"ok": True}


class StatusIn(BaseModel):
    status: str = Field(pattern="^(in_progress|under_review|blocked|completed|cancelled|assigned)$")
    reason: str | None = None


@router.post("/{tid}/status")
def set_status(tid: str, body: StatusIn, ctx: Ctx = Depends(get_ctx)):
    db = ctx.db
    t = _load(ctx, tid)
    is_assignee = ctx.uid in _assignees(db, t.id)
    if not (is_assignee or _can_manage(ctx, t)):
        raise Forbidden("المهمة ليست مسندة إليك")
    if t.status in ("completed", "cancelled"):
        raise Conflict("المهمة منتهية")
    if body.status == "cancelled" and (t.source == "workflow" or not _can_manage(ctx, t)):
        raise Forbidden("لا يمكن إلغاء مهام مسار العمل يدويًا")
    if body.status in ("blocked",) and not body.reason:
        raise Validation("اذكر سبب التعطل")
    if body.status in ("in_progress", "completed"):
        pending = db.execute(select(Task.task_number).join(TaskDependency, TaskDependency.depends_on_id == Task.id).where(
            TaskDependency.task_id == t.id, Task.status != "completed")).scalars().all()
        if pending:
            raise Conflict("المهمة تعتمد على مهام لم تكتمل: " + "، ".join(pending))
    if body.status == "completed":
        open_subs = db.execute(select(Task.id).where(Task.parent_task_id == t.id, Task.is_required.is_(True),
                                                     Task.status.notin_(("completed", "cancelled")))).all()
        if open_subs:
            raise Conflict("أكمل المهام الفرعية الإلزامية أولًا")
        if t.stage_instance_id:
            st = db.get(WorkflowInstanceStage, t.stage_instance_id)
            if st.kind != "task":
                raise Validation("هذه مهمة مراجعة/اعتماد؛ استخدم قرار المرحلة (اعتماد/إرجاع/رفض)")
            wf.act(db, ctx, st.id, "completed", body.reason)
            ctx.commit()
            return {"ok": True}
    old = t.status
    t.status = body.status
    if body.status == "completed":
        t.completed_at, t.progress = utcnow(), 100
        for a in db.execute(select(TaskAssignee).where(TaskAssignee.task_id == t.id, TaskAssignee.is_active.is_(True))).scalars():
            a.is_active, a.ended_at = False, utcnow()
    if body.status == "blocked":
        t.block_reason = body.reason
    if t.request_id:
        signals.activity(db, "request", t.request_id, f"task_{body.status}", f"المهمة {t.task_number}: {old} ← {body.status}", ctx.uid,
                         request_id=t.request_id, task_id=t.id, reason=body.reason)
    signals.emit(db, "task.updated", wf.task_payload(db, t))
    # the person who assigned the task (and the request owner) sees the change at once
    label = {"in_progress": "بدأ تنفيذ", "under_review": "أُرسلت للمراجعة", "blocked": "تعطّلت", "completed": "اكتملت",
             "assigned": "أُعيدت للتنفيذ", "cancelled": "أُلغيت"}.get(body.status, body.status)
    req = db.get(Request, t.request_id) if t.request_id else None
    signals.notify(db, [t.created_by, req.owner_user_id if req else None], "task.status",
                   f"المهمة {t.task_number} {label}: {t.title}"[:300], body.reason, link=f"/tasks/{t.id}",
                   entity_type="task", entity_id=t.id, exclude=ctx.uid,
                   priority="high" if body.status in ("blocked", "under_review") else "normal")
    ctx.audit("task.status", "task", t.id, old={"status": old}, new={"status": body.status}, reason=body.reason)
    ctx.commit()
    return {"ok": True}


class ReassignIn(BaseModel):
    user_ids: list[str] = Field(min_length=1)
    reason: str = Field(min_length=3)


@router.post("/{tid}/reassign")
def reassign(tid: str, body: ReassignIn, ctx: Ctx = Depends(get_ctx)):
    db = ctx.db
    t = _load(ctx, tid)
    if not _can_manage(ctx, t):
        ctx.deny("tasks.reassign", "task", tid)
        raise Forbidden()
    if t.status not in OPEN:
        raise Conflict("المهمة منتهية")
    now = utcnow()
    old = _assignees(db, t.id)
    for a in db.execute(select(TaskAssignee).where(TaskAssignee.task_id == t.id, TaskAssignee.is_active.is_(True))).scalars():
        a.is_active, a.ended_at = False, now
    for u in dict.fromkeys(body.user_ids):
        usr = db.get(User, u)
        if not usr or usr.status != "active":
            raise Validation("مستخدم غير متاح")
        db.add(TaskAssignee(task_id=t.id, user_id=u, assigned_by=ctx.uid))
    if t.stage_instance_id:
        st = db.get(WorkflowInstanceStage, t.stage_instance_id)
        st.assigned_user_id = body.user_ids[0] if len(body.user_ids) == 1 else None
    if t.request_id:
        signals.activity(db, "request", t.request_id, "task_reassigned", f"إعادة إسناد المهمة {t.task_number}", ctx.uid,
                         request_id=t.request_id, task_id=t.id, old={"assignees": old}, new={"assignees": body.user_ids}, reason=body.reason)
    signals.notify(db, body.user_ids, "task.assigned", f"أُسندت إليك مهمة: {t.title}", body.reason, link=f"/tasks/{t.id}",
                   entity_type="task", entity_id=t.id)
    signals.emit(db, "task.updated", wf.task_payload(db, t))
    ctx.audit("task.reassign", "task", t.id, old={"assignees": old}, new={"assignees": body.user_ids}, reason=body.reason)
    ctx.commit()
    return {"ok": True}


class DelegateIn(BaseModel):
    user_id: str
    reason: str = Field(min_length=3)


@router.post("/{tid}/delegate")
def delegate(tid: str, body: DelegateIn, ctx: Ctx = Depends(get_ctx)):
    db = ctx.db
    t = _load(ctx, tid)
    if ctx.uid not in _assignees(db, t.id):
        raise Forbidden("التفويض متاح للمسؤول الحالي عن المهمة فقط")
    if t.stage_instance_id:
        st = db.get(WorkflowInstanceStage, t.stage_instance_id)
        if st.kind in ("approval", "executive_approval"):
            raise Forbidden("لا يمكن تفويض مراحل الاعتماد الرسمي من هنا؛ التفويض الرسمي يتم عبر مصفوفة السلطات")
    usr = db.get(User, body.user_id)
    if not usr or usr.status != "active" or usr.id == ctx.uid:
        raise Validation("اختر مستخدمًا صالحًا")
    db.add(TaskAssignee(task_id=t.id, user_id=usr.id, role="delegate", delegated_from_user_id=ctx.uid, assigned_by=ctx.uid))
    if t.request_id:
        signals.activity(db, "request", t.request_id, "task_delegated", f"تفويض المهمة {t.task_number} إلى {usr.display_name}", ctx.uid,
                         request_id=t.request_id, task_id=t.id, reason=body.reason)
    signals.notify(db, [usr.id], "task.assigned", f"فُوضت إليك مهمة: {t.title}", body.reason, link=f"/tasks/{t.id}", entity_type="task", entity_id=t.id)
    ctx.audit("task.delegate", "task", t.id, new={"to": usr.id}, reason=body.reason)
    ctx.commit()
    return {"ok": True}


class CommentIn(BaseModel):
    body: str = Field(min_length=1, max_length=5000)


@router.post("/{tid}/comments")
def comment(tid: str, body: CommentIn, ctx: Ctx = Depends(get_ctx)):
    t = _load(ctx, tid)
    ctx.db.add(Comment(entity_type="task", entity_id=t.id, request_id=t.request_id, author_id=ctx.uid, body=body.body.strip()))
    others = [u for u in _assignees(ctx.db, t.id) + [t.created_by] if u and u != ctx.uid]
    signals.notify(ctx.db, others, "task.assigned", f"تعليق جديد على المهمة {t.task_number}", body.body[:200], link=f"/tasks/{t.id}",
                   entity_type="task", entity_id=t.id)
    ctx.commit()
    return {"ok": True}


class DelayIn(BaseModel):
    reason: str = Field(min_length=3)


@router.post("/{tid}/delay-reason")
def delay(tid: str, body: DelayIn, ctx: Ctx = Depends(get_ctx)):
    t = _load(ctx, tid)
    if ctx.uid not in _assignees(ctx.db, t.id) and not _can_manage(ctx, t):
        raise Forbidden()
    t.delay_reason = body.reason
    if t.request_id:
        signals.activity(ctx.db, "request", t.request_id, "delay_reason", f"سبب تأخير المهمة {t.task_number}", ctx.uid,
                         request_id=t.request_id, task_id=t.id, reason=body.reason)
    ctx.commit()
    return {"ok": True}


class DependencyIn(BaseModel):
    depends_on_id: str


def _creates_cycle(db, task_id: str, depends_on_id: str) -> bool:
    """True if depends_on_id (transitively) depends on task_id."""
    seen, stack = set(), [depends_on_id]
    while stack:
        cur = stack.pop()
        if cur == task_id:
            return True
        if cur in seen:
            continue
        seen.add(cur)
        stack.extend(db.execute(select(TaskDependency.depends_on_id).where(TaskDependency.task_id == cur)).scalars())
    return False


@router.post("/{tid}/dependencies")
def add_dependency(tid: str, body: DependencyIn, ctx: Ctx = Depends(get_ctx)):
    t = _load(ctx, tid)
    if not _can_manage(ctx, t):
        raise Forbidden()
    dep = _load(ctx, body.depends_on_id)
    if dep.id == t.id or _creates_cycle(ctx.db, t.id, dep.id):
        raise Validation("لا يمكن إنشاء اعتماد دائري بين المهام")
    if ctx.db.execute(select(TaskDependency.id).where(TaskDependency.task_id == t.id, TaskDependency.depends_on_id == dep.id)).first():
        raise Conflict("الاعتماد موجود بالفعل")
    ctx.db.add(TaskDependency(task_id=t.id, depends_on_id=dep.id))
    ctx.audit("task.dependency_add", "task", t.id, new={"depends_on": dep.id})
    ctx.commit()
    return {"ok": True}


@router.delete("/{tid}/dependencies/{dep_id}")
def remove_dependency(tid: str, dep_id: str, ctx: Ctx = Depends(get_ctx)):
    t = _load(ctx, tid)
    if not _can_manage(ctx, t):
        raise Forbidden()
    row_ = ctx.db.execute(select(TaskDependency).where(TaskDependency.task_id == t.id, TaskDependency.depends_on_id == dep_id)).scalar_one_or_none()
    if not row_:
        raise NotFound()
    ctx.db.delete(row_)
    ctx.audit("task.dependency_remove", "task", t.id, old={"depends_on": dep_id})
    ctx.commit()
    return {"ok": True}


class AttachIn(BaseModel):
    document_id: str


@router.post("/{tid}/attachments")
def attach_existing(tid: str, body: AttachIn, ctx: Ctx = Depends(get_ctx)):
    t = _load(ctx, tid)
    doc = ctx.db.get(Document, body.document_id)
    if not doc or not doc_access.evaluate(ctx, doc, "view_metadata").allowed:
        raise NotFound()
    ctx.db.add(TaskAttachment(task_id=t.id, document_id=doc.id, added_by=ctx.uid))
    ctx.audit("task.attach", "task", t.id, new={"document": doc.id})
    ctx.commit()
    return {"ok": True}


@router.post("/{tid}/attachments/upload")
async def attach_upload(tid: str, ctx: Ctx = Depends(get_ctx), file: UploadFile = File(...), title: str = Form(None)):
    t = _load(ctx, tid)
    if ctx.uid not in _assignees(ctx.db, t.id) and not _can_manage(ctx, t):
        raise Forbidden()
    att = ctx.db.execute(select(DocumentType).where(DocumentType.code == "attachment")).scalar_one()
    data = await file.read()
    level = None
    if t.request_id:
        req = ctx.db.get(Request, t.request_id)
        level = req.confidentiality_level_id
    doc = doc_svc.create_document(ctx.db, ctx, title=title or file.filename or "مرفق مهمة", document_type_id=att.id,
                                  confidentiality_level_id=level, department_id=t.department_id, file=(file.filename, data))
    ctx.db.add(TaskAttachment(task_id=t.id, document_id=doc.id, added_by=ctx.uid))
    if t.request_id:
        from ..models import RequestDocument
        ctx.db.add(RequestDocument(request_id=t.request_id, document_id=doc.id, link_role="attachment", linked_by=ctx.uid))
    ctx.commit()
    return {"id": doc.id, "doc_code": doc.doc_code}


_ = (and_, row)
