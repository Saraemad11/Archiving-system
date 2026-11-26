"""Requests: unified request workspace, lifecycle, comments, timeline, closure/reopen."""
from __future__ import annotations

import csv
import io
from datetime import date, datetime, timedelta

from fastapi import APIRouter, Depends
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import and_, or_, select

from ..core import signals
from ..core.context import Ctx, get_ctx
from ..core.errors import Conflict, Forbidden, NotFound, Validation
from ..models import (ActivityEvent, Approval, ArchiveRecord, Comment, DeliveryRecord, DispatchRecord, Document,
                      DocumentAccessGrant, Letter, Request, RequestAssignee, RequestClosure, RequestDocument, RequestType,
                      Task, TaskAssignee, User, Workflow, WorkflowInstanceStage, utcnow)
from ..services import doc_access
from ..services import requests as req_svc
from ..services import workflow as wf
from .common import Page, iso, level_brief, level_map, like, row, unit_names, user_names

router = APIRouter(tags=["requests"])
STATUS_AR = {"draft": "مسودة", "submitted": "مقدم", "in_progress": "قيد التنفيذ", "pending_closure": "بانتظار الإغلاق",
             "closed": "مغلق", "rejected": "مرفوض", "cancelled": "ملغى"}


@router.get("/request-types")
def request_types(ctx: Ctx = Depends(get_ctx), include_inactive: bool = False):
    stmt = select(RequestType, Workflow).outerjoin(Workflow, Workflow.id == RequestType.workflow_id)
    if not include_inactive:
        stmt = stmt.where(RequestType.is_active.is_(True))
    return [{**row(rt), "workflow": {"id": w.id, "name_ar": w.name_ar} if w else None} for rt, w in ctx.db.execute(stmt.order_by(RequestType.name_ar))]


def _load(ctx: Ctx, rid: str) -> Request:
    req = ctx.db.get(Request, rid)
    if not req or not req_svc.can_view_request(ctx, req):
        if req:
            ctx.deny("request:view", "request", rid)
        raise NotFound()
    return req


def _brief(r: Request, types, users, units, levels) -> dict:
    rt = types.get(r.request_type_id)
    overdue = bool(r.deadline and r.deadline < utcnow() and r.status not in ("closed", "cancelled", "rejected"))
    return {"id": r.id, "request_number": r.request_number, "title": r.title, "status": r.status,
            "status_ar": STATUS_AR.get(r.status, r.status), "priority": r.priority, "deadline": iso(r.deadline),
            "overdue": overdue, "type": {"id": rt.id, "code": rt.code, "name_ar": rt.name_ar} if rt else None,
            "owner": {"id": r.owner_user_id, "name": users.get(r.owner_user_id)},
            "department": {"id": r.department_id, "name": units.get(r.department_id)} if r.department_id else None,
            "confidentiality": level_brief(levels.get(r.confidentiality_level_id)) if r.confidentiality_level_id else None,
            "created_at": iso(r.created_at), "updated_at": iso(r.updated_at), "closed_at": iso(r.closed_at)}


def _filtered(ctx: Ctx, status, type_id, priority, department_id, q, box, overdue, date_from, date_to):
    stmt = select(Request).where(req_svc.visible_requests_filter(ctx))
    if status:
        stmt = stmt.where(Request.status.in_(status.split(",")))
    if type_id:
        stmt = stmt.where(Request.request_type_id == type_id)
    if priority:
        stmt = stmt.where(Request.priority == priority)
    if department_id:
        stmt = stmt.where(Request.department_id == department_id)
    if date_from:
        stmt = stmt.where(Request.created_at >= date_from)
    if date_to:
        stmt = stmt.where(Request.created_at < date_to + timedelta(days=1))
    if overdue:
        stmt = stmt.where(Request.deadline < utcnow(), Request.status.notin_(("closed", "cancelled", "rejected")))
    if box == "mine":
        stmt = stmt.where(Request.owner_user_id == ctx.uid)
    elif box == "assigned":
        part = select(Task.request_id).join(TaskAssignee, TaskAssignee.task_id == Task.id).where(
            TaskAssignee.user_id == ctx.uid, TaskAssignee.is_active.is_(True))
        stmt = stmt.where(or_(Request.id.in_(part), Request.id.in_(select(RequestAssignee.request_id).where(RequestAssignee.user_id == ctx.uid))))
    if q:
        p = like(q)
        stmt = stmt.where(or_(Request.title.ilike(p), Request.request_number.ilike(p), Request.description.ilike(p)))
    return stmt


@router.get("/requests")
def list_requests(ctx: Ctx = Depends(get_ctx), page: Page = Depends(), status: str | None = None, type_id: str | None = None,
                  priority: str | None = None, department_id: str | None = None, q: str | None = None,
                  box: str | None = None, overdue: bool = False, date_from: date | None = None, date_to: date | None = None):
    db = ctx.db
    stmt = _filtered(ctx, status, type_id, priority, department_id, q, box, overdue, date_from, date_to)
    rows, total = page.apply(db, stmt.order_by(Request.updated_at.desc()))
    reqs = [r[0] for r in rows]
    types = {t.id: t for t in db.execute(select(RequestType)).scalars()}
    users = user_names(db, [r.owner_user_id for r in reqs])
    units = unit_names(db, [r.department_id for r in reqs])
    levels = level_map(db)
    items = []
    for r in reqs:
        b = _brief(r, types, users, units, levels)
        if r.current_instance_id:
            st = db.execute(select(WorkflowInstanceStage.name_ar).where(WorkflowInstanceStage.instance_id == r.current_instance_id,
                                                                        WorkflowInstanceStage.status == "active")).scalars().all()
            b["current_stage"] = "، ".join(st) if st else None
            b["progress"] = wf.process_view(db, r)["progress"] if r.status not in ("draft",) else 0
        items.append(b)
    return page.wrap(items, total)


@router.get("/requests/export")
def export_requests(ctx: Ctx = Depends(get_ctx), status: str | None = None, type_id: str | None = None,
                    department_id: str | None = None, q: str | None = None, date_from: date | None = None, date_to: date | None = None):
    ctx.require("requests.export")
    db = ctx.db
    stmt = _filtered(ctx, status, type_id, None, department_id, q, None, False, date_from, date_to)
    reqs = db.execute(stmt.order_by(Request.created_at.desc()).limit(10000)).scalars().all()
    types = {t.id: t for t in db.execute(select(RequestType)).scalars()}
    users = user_names(db, [r.owner_user_id for r in reqs])
    units = unit_names(db, [r.department_id for r in reqs])
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["رقم الطلب", "العنوان", "النوع", "الحالة", "الأولوية", "المالك", "الإدارة", "تاريخ الإنشاء", "الموعد النهائي", "تاريخ الإغلاق"])
    for r in reqs:
        w.writerow([r.request_number, r.title, types[r.request_type_id].name_ar if r.request_type_id in types else "",
                    STATUS_AR.get(r.status, r.status), r.priority, users.get(r.owner_user_id, ""), units.get(r.department_id, ""),
                    iso(r.created_at), iso(r.deadline) or "", iso(r.closed_at) or ""])
    ctx.audit("requests.export", "request", None, new={"rows": len(reqs)})
    ctx.commit()
    return Response("﻿" + buf.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="requests.csv"'})


class RequestIn(BaseModel):
    request_type_id: str
    title: str = Field(min_length=3, max_length=500)
    description: str | None = None
    department_id: str | None = None
    priority: str = Field(default="normal", pattern="^(low|normal|high|urgent)$")
    deadline: datetime | None = None
    confidentiality_level_id: str | None = None
    custom_fields: dict = {}
    submit: bool = False
    document_ids: list[str] = []


@router.post("/requests")
def create_request(body: RequestIn, ctx: Ctx = Depends(get_ctx)):
    ctx.require("requests.create")
    rt = ctx.db.get(RequestType, body.request_type_id)
    if rt and rt.code in ("outgoing_letter", "incoming_letter", "hr_leave"):
        raise Validation("يُنشأ هذا النوع من الطلبات من وحدته المختصة (الصادر/الوارد/الإجازات)")
    req = req_svc.create_request(ctx.db, ctx, type_id=body.request_type_id, title=body.title, description=body.description,
                                 department_id=body.department_id, priority=body.priority, deadline=body.deadline,
                                 confidentiality_level_id=body.confidentiality_level_id, custom_fields=body.custom_fields)
    for did in body.document_ids:
        doc = ctx.db.get(Document, did)
        if not doc or not doc_access.evaluate(ctx, doc, "view_metadata").allowed:
            raise Validation("أحد المستندات المرتبطة غير متاح")
        ctx.db.add(RequestDocument(request_id=req.id, document_id=did, link_role="attachment", linked_by=ctx.uid))
    if body.submit:
        ctx.db.flush()
        req_svc.submit_request(ctx.db, ctx, req)
    ctx.commit()
    return {"id": req.id, "request_number": req.request_number}


@router.get("/requests/{rid}")
def get_request(rid: str, ctx: Ctx = Depends(get_ctx)):
    """Unified Request Workspace: everything about one request on one page, filtered by the caller's rights."""
    db = ctx.db
    req = _load(ctx, rid)
    rt = db.get(RequestType, req.request_type_id)
    levels = level_map(db)
    process = wf.process_view(db, req)
    tasks = list(db.execute(select(Task).where(Task.request_id == req.id).order_by(Task.created_at)).scalars())
    t_assign: dict[str, list] = {}
    for ta in db.execute(select(TaskAssignee).where(TaskAssignee.task_id.in_([t.id for t in tasks]))).scalars() if tasks else []:
        t_assign.setdefault(ta.task_id, []).append(ta)
    links = db.execute(select(RequestDocument, Document).join(Document, Document.id == RequestDocument.document_id)
                       .where(RequestDocument.request_id == req.id)).all()
    docs, hidden = [], 0
    for rd, d in links:
        if doc_access.evaluate(ctx, d, "view_metadata", levels).allowed:
            docs.append({"id": d.id, "doc_code": d.doc_code, "title": d.title, "status": d.status, "link_role": rd.link_role,
                         "confidentiality": level_brief(levels.get(d.confidentiality_level_id)),
                         "current_version_id": d.current_version_id, "official_version_id": d.official_version_id,
                         "can_view_original": doc_access.evaluate(ctx, d, "view_original", levels).allowed})
        else:
            hidden += 1
    letters = db.execute(select(Letter).where(Letter.request_id == req.id)).scalars().all()
    dispatches = []
    for lt in letters:
        for d in db.execute(select(DispatchRecord).where(DispatchRecord.letter_id == lt.id).order_by(DispatchRecord.attempt_no)).scalars():
            dl = db.execute(select(DeliveryRecord).where(DeliveryRecord.dispatch_id == d.id)).scalar_one_or_none()
            dispatches.append({**row(d), "delivery": row(dl) if dl else None})
    approvals = list(db.execute(select(Approval).where(Approval.request_id == req.id).order_by(Approval.created_at)).scalars())
    stages = {s.id: s for s in db.execute(select(WorkflowInstanceStage).where(WorkflowInstanceStage.request_id == req.id)).scalars()}
    comments = list(db.execute(select(Comment).where(Comment.entity_type == "request", Comment.entity_id == req.id).order_by(Comment.created_at)).scalars())
    closures = list(db.execute(select(RequestClosure).where(RequestClosure.request_id == req.id).order_by(RequestClosure.closed_at)).scalars())
    assignees = list(db.execute(select(RequestAssignee).where(RequestAssignee.request_id == req.id, RequestAssignee.is_active.is_(True))).scalars())
    uids = [req.owner_user_id, req.created_by, req.closed_by] + [a.actor_id for a in approvals] + [c.author_id for c in comments]
    uids += [ta.user_id for lst in t_assign.values() for ta in lst] + [a.user_id for a in assignees] + [c.closed_by for c in closures] + [c.reopened_by for c in closures]
    users = user_names(db, uids)
    units = unit_names(db, [req.department_id])
    archive = []
    for d in docs:
        ar = db.execute(select(ArchiveRecord).where(ArchiveRecord.document_id == d["id"])).scalar_one_or_none()
        if ar:
            archive.append({"doc_code": d["doc_code"], **row(ar)})
    my_stages = []
    for s in stages.values():
        if s.status == "active" and ctx.uid in wf.stage_assignees(db, s):
            my_stages.append({"id": s.id, "name_ar": s.name_ar, "kind": s.kind, "decisions": list(wf.DECISIONS.get(s.kind, ())),
                              "due_at": iso(s.due_at)})
    grants = []
    for d in docs:
        doc = db.get(Document, d["id"])
        if doc_access.evaluate(ctx, doc, "manage_access", levels).allowed:
            for g in db.execute(select(DocumentAccessGrant).where(DocumentAccessGrant.document_id == doc.id, DocumentAccessGrant.revoked_at.is_(None))).scalars():
                grants.append({"doc_code": doc.doc_code, **row(g)})
    is_owner = req.owner_user_id == ctx.uid
    in_scope = (lambda p: ctx.can(p, req.department_id) if req.department_id else ctx.units_for(p) is None)
    closed_like = req.status in ("closed", "cancelled", "rejected")
    out = _brief(req, {rt.id: rt} if rt else {}, users, units, levels)
    now = utcnow()
    out.update({
        "description": req.description, "custom_fields": req.custom_fields, "fields_schema": rt.fields_schema if rt else [],
        "submitted_at": iso(req.submitted_at), "delay_reason": req.delay_reason,
        "created_by": users.get(req.created_by), "process": process,
        "my_active_stages": my_stages,
        "tasks": [{"id": t.id, "task_number": t.task_number, "title": t.title, "status": t.status, "priority": t.priority,
                   "due_at": iso(t.due_at), "parent_task_id": t.parent_task_id, "progress": t.progress, "source": t.source,
                   "is_required": t.is_required, "overdue": bool(t.due_at and t.due_at < now and t.status not in ("completed", "cancelled")),
                   "stage_instance_id": t.stage_instance_id, "delay_reason": t.delay_reason,
                   "assignees": [{"id": ta.user_id, "name": users.get(ta.user_id), "active": ta.is_active, "role": ta.role} for ta in t_assign.get(t.id, [])]}
                  for t in tasks],
        "documents": docs, "hidden_documents": hidden,
        "letters": [{"id": lt.id, "direction": lt.direction, "letter_number": lt.letter_number, "subject": lt.subject, "status": lt.status} for lt in letters],
        "dispatches": dispatches,
        "approvals": [{"id": a.id, "kind": a.kind, "decision": a.decision, "actor": users.get(a.actor_id), "comment": a.comment,
                       "stage": stages[a.stage_instance_id].name_ar if a.stage_instance_id in stages else None,
                       "with_authority": bool(a.authority_id), "at": iso(a.created_at)} for a in approvals],
        "comments": [{"id": c.id, "author": users.get(c.author_id), "author_id": c.author_id, "body": c.body, "stage_key": c.stage_key,
                      "at": iso(c.created_at)} for c in comments],
        "closures": [{"closed_at": iso(c.closed_at), "closed_by": users.get(c.closed_by), "note": c.note, "checklist": c.checklist,
                      "reopened_at": iso(c.reopened_at), "reopened_by": users.get(c.reopened_by), "reopen_reason": c.reopen_reason,
                      "reopen_actions": c.reopen_actions} for c in closures],
        "closure_checklist": req_svc.closure_checklist(db, req) if req.status not in ("draft",) else [],
        "archive": archive, "access_grants": grants,
        "assignees": [{"id": a.user_id, "name": users.get(a.user_id), "role": a.role} for a in assignees],
        "can": {
            "edit": not closed_like and (is_owner and req.status == "draft" or in_scope("requests.edit")),
            "submit": is_owner and req.status == "draft",
            "cancel": not closed_like and (is_owner and req.status in ("draft", "submitted", "in_progress") or in_scope("requests.cancel")),
            "close": req.status == "pending_closure" and (is_owner or in_scope("requests.close")),
            "reopen": req.status == "closed" and in_scope("requests.reopen"),
            "assign": not closed_like and in_scope("requests.assign"),
            "add_task": not closed_like and (is_owner or in_scope("tasks.assign")),
            "comment": True, "attach": not closed_like,
        },
    })
    return out


class RequestUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=3, max_length=500)
    description: str | None = None
    priority: str | None = Field(default=None, pattern="^(low|normal|high|urgent)$")
    deadline: datetime | None = None
    custom_fields: dict | None = None
    department_id: str | None = None


@router.patch("/requests/{rid}")
def update_request(rid: str, body: RequestUpdate, ctx: Ctx = Depends(get_ctx)):
    req = _load(ctx, rid)
    owner_draft = req.owner_user_id == ctx.uid and req.status == "draft"
    if not owner_draft:
        ctx.require("requests.edit", req.department_id, "request", rid) if req.department_id else ctx.require("requests.edit")
    if req.status in ("closed", "cancelled", "rejected"):
        raise Conflict("لا يمكن تعديل طلب منتهٍ")
    data = body.model_dump(exclude_unset=True)
    if "department_id" in data and req.status != "draft":
        raise Conflict("لا يمكن تغيير الإدارة بعد تقديم الطلب")
    old = {k: iso(getattr(req, k)) for k in data}
    for k, v in data.items():
        setattr(req, k, v)
    new = {k: iso(v) for k, v in data.items()}
    signals.activity(ctx.db, "request", req.id, "updated", "تعديل بيانات الطلب", ctx.uid, request_id=req.id, old=old, new=new)
    ctx.audit("request.update", "request", req.id, old=old, new=new)
    ctx.commit()
    return {"ok": True}


@router.post("/requests/{rid}/submit")
def submit(rid: str, ctx: Ctx = Depends(get_ctx)):
    req = _load(ctx, rid)
    if req.owner_user_id != ctx.uid:
        raise Forbidden("تقديم الطلب متاح لمالكه فقط")
    req_svc.submit_request(ctx.db, ctx, req)
    ctx.audit("request.submit", "request", req.id)
    ctx.commit()
    return {"ok": True}


class ReasonIn(BaseModel):
    reason: str = Field(min_length=3)


@router.post("/requests/{rid}/cancel")
def cancel(rid: str, body: ReasonIn, ctx: Ctx = Depends(get_ctx)):
    req = _load(ctx, rid)
    if not (req.owner_user_id == ctx.uid and req.status in ("draft", "submitted", "in_progress")):
        ctx.require("requests.cancel", req.department_id, "request", rid) if req.department_id else ctx.require("requests.cancel")
    if req.status in ("closed", "cancelled", "rejected"):
        raise Conflict("الطلب منتهٍ بالفعل")
    if req.current_instance_id:
        wf.cancel(ctx.db, ctx, req, body.reason)
    req.status = "cancelled"
    for t in ctx.db.execute(select(Task).where(Task.request_id == req.id, Task.status.notin_(("completed", "cancelled")))).scalars():
        t.status = "cancelled"
    signals.activity(ctx.db, "request", req.id, "cancelled", "إلغاء الطلب", ctx.uid, request_id=req.id, reason=body.reason)
    ctx.audit("request.cancel", "request", req.id, reason=body.reason)
    ctx.commit()
    return {"ok": True}


class CloseIn(BaseModel):
    note: str | None = None


@router.post("/requests/{rid}/close")
def close(rid: str, body: CloseIn, ctx: Ctx = Depends(get_ctx)):
    req = _load(ctx, rid)
    if req.owner_user_id != ctx.uid:
        ctx.require("requests.close", req.department_id, "request", rid) if req.department_id else ctx.require("requests.close")
    req_svc.close_request(ctx.db, ctx, req, body.note)
    ctx.commit()
    return {"ok": True}


class ReopenIn(BaseModel):
    reason: str = Field(min_length=5)
    actions: str = Field(min_length=3)


@router.post("/requests/{rid}/reopen")
def reopen(rid: str, body: ReopenIn, ctx: Ctx = Depends(get_ctx)):
    req = _load(ctx, rid)
    ctx.require("requests.reopen", req.department_id, "request", rid) if req.department_id else ctx.require("requests.reopen")
    t = req_svc.reopen_request(ctx.db, ctx, req, body.reason, body.actions)
    ctx.commit()
    return {"ok": True, "task_id": t.id}


class AssigneeIn(BaseModel):
    user_id: str
    role: str = Field(default="assignee", pattern="^(assignee|watcher|coordinator)$")


@router.post("/requests/{rid}/assignees")
def add_assignee(rid: str, body: AssigneeIn, ctx: Ctx = Depends(get_ctx)):
    req = _load(ctx, rid)
    ctx.require("requests.assign", req.department_id, "request", rid) if req.department_id else ctx.require("requests.assign")
    u = ctx.db.get(User, body.user_id)
    if not u or u.status != "active":
        raise Validation("المستخدم غير متاح")
    if ctx.db.execute(select(RequestAssignee).where(RequestAssignee.request_id == req.id, RequestAssignee.user_id == u.id,
                                                    RequestAssignee.role == body.role)).first():
        raise Conflict("المستخدم مُسند بالفعل")
    ctx.db.add(RequestAssignee(request_id=req.id, user_id=u.id, role=body.role, assigned_by=ctx.uid))
    signals.activity(ctx.db, "request", req.id, "assigned", f"إسناد الطلب إلى {u.display_name} ({body.role})", ctx.uid, request_id=req.id)
    signals.notify(ctx.db, [u.id], "request.created", f"أُسند إليك الطلب {req.request_number}", req.title,
                   link=f"/requests/{req.id}", entity_type="request", entity_id=req.id)
    ctx.audit("request.assign", "request", req.id, new={"user": u.id, "role": body.role})
    ctx.commit()
    return {"ok": True}


@router.delete("/requests/{rid}/assignees/{uid}")
def remove_assignee(rid: str, uid: str, ctx: Ctx = Depends(get_ctx)):
    req = _load(ctx, rid)
    ctx.require("requests.assign", req.department_id, "request", rid) if req.department_id else ctx.require("requests.assign")
    for a in ctx.db.execute(select(RequestAssignee).where(RequestAssignee.request_id == req.id, RequestAssignee.user_id == uid,
                                                          RequestAssignee.is_active.is_(True))).scalars():
        a.is_active = False
    signals.activity(ctx.db, "request", req.id, "unassigned", "إلغاء إسناد", ctx.uid, request_id=req.id, old={"user": uid})
    ctx.audit("request.unassign", "request", req.id, old={"user": uid})
    ctx.commit()
    return {"ok": True}


class CommentIn(BaseModel):
    body: str = Field(min_length=1, max_length=5000)
    stage_key: str | None = None


@router.post("/requests/{rid}/comments")
def add_comment(rid: str, body: CommentIn, ctx: Ctx = Depends(get_ctx)):
    req = _load(ctx, rid)
    c = Comment(entity_type="request", entity_id=req.id, request_id=req.id, author_id=ctx.uid, body=body.body.strip(), stage_key=body.stage_key)
    ctx.db.add(c)
    signals.activity(ctx.db, "request", req.id, "comment", "إضافة تعليق", ctx.uid, request_id=req.id, stage_key=body.stage_key)
    # a reply from the owner clears a pending clarification request
    if req.owner_user_id == ctx.uid:
        for t in ctx.db.execute(select(Task).where(Task.request_id == req.id, Task.status == "blocked", Task.stage_instance_id.is_not(None))).scalars():
            t.status, t.block_reason = "assigned", None
            ids = list(ctx.db.execute(select(TaskAssignee.user_id).where(TaskAssignee.task_id == t.id, TaskAssignee.is_active.is_(True))).scalars())
            signals.notify(ctx.db, ids, "review.required", f"تم الرد على طلب الإيضاح: {req.title}", body.body[:200],
                           link=f"/requests/{req.id}", entity_type="request", entity_id=req.id)
    ctx.commit()
    return {"id": c.id}


class DocLinkIn(BaseModel):
    document_id: str
    link_role: str = Field(default="reference", pattern="^(attachment|reference|evidence|draft)$")


@router.post("/requests/{rid}/documents")
def link_document(rid: str, body: DocLinkIn, ctx: Ctx = Depends(get_ctx)):
    req = _load(ctx, rid)
    doc = ctx.db.get(Document, body.document_id)
    if not doc or not doc_access.evaluate(ctx, doc, "view_metadata").allowed:
        raise NotFound()
    ctx.db.add(RequestDocument(request_id=req.id, document_id=doc.id, link_role=body.link_role, linked_by=ctx.uid))
    signals.activity(ctx.db, "request", req.id, "document_linked", f"ربط المستند {doc.doc_code}", ctx.uid, request_id=req.id)
    ctx.audit("request.link_document", "request", req.id, new={"document": doc.id})
    ctx.commit()
    return {"ok": True}


class DelayIn(BaseModel):
    reason: str = Field(min_length=3)
    stage_id: str | None = None


@router.post("/requests/{rid}/delay-reason")
def delay_reason(rid: str, body: DelayIn, ctx: Ctx = Depends(get_ctx)):
    req = _load(ctx, rid)
    if body.stage_id:
        s = ctx.db.get(WorkflowInstanceStage, body.stage_id)
        if not s or s.request_id != req.id:
            raise NotFound()
        if ctx.uid not in wf.stage_assignees(ctx.db, s) and req.owner_user_id != ctx.uid:
            raise Forbidden()
        s.delay_reason = body.reason
    else:
        if req.owner_user_id != ctx.uid:
            ctx.require("requests.edit", req.department_id) if req.department_id else ctx.require("requests.edit")
        req.delay_reason = body.reason
    signals.activity(ctx.db, "request", req.id, "delay_reason", "تسجيل سبب التأخير", ctx.uid, request_id=req.id, reason=body.reason)
    ctx.commit()
    return {"ok": True}


@router.get("/requests/{rid}/timeline")
def timeline(rid: str, ctx: Ctx = Depends(get_ctx), actor_id: str | None = None, action: str | None = None,
             stage_key: str | None = None, date_from: date | None = None, date_to: date | None = None):
    req = _load(ctx, rid)
    stmt = select(ActivityEvent).where(or_(ActivityEvent.request_id == req.id,
                                           and_(ActivityEvent.entity_type == "request", ActivityEvent.entity_id == req.id)))
    if actor_id:
        stmt = stmt.where(ActivityEvent.actor_id == actor_id)
    if action:
        stmt = stmt.where(ActivityEvent.action.like(action.replace("*", "%")))
    if stage_key:
        stmt = stmt.where(ActivityEvent.stage_key == stage_key)
    if date_from:
        stmt = stmt.where(ActivityEvent.created_at >= date_from)
    if date_to:
        stmt = stmt.where(ActivityEvent.created_at < date_to + timedelta(days=1))
    evs = ctx.db.execute(stmt.order_by(ActivityEvent.created_at.asc()).limit(1000)).scalars().all()
    names = user_names(ctx.db, [e.actor_id for e in evs])
    return [{"id": e.id, "at": iso(e.created_at), "actor": names.get(e.actor_id) or "النظام", "actor_id": e.actor_id,
             "action": e.action, "summary": e.summary, "reason": e.reason, "old": e.old_value, "new": e.new_value,
             "stage_key": e.stage_key, "task_id": e.task_id, "entity_type": e.entity_type} for e in evs]
