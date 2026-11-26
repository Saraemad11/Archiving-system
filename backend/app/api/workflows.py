"""Workflow builder (versioned definitions), stage decisions, Review Box and Executive Approval Center."""
from __future__ import annotations

import copy

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from ..core.context import Ctx, get_ctx
from ..core.errors import Conflict, NotFound, Validation
from ..models import (Approval, Authority, Request, RequestType, Role, Task, TaskAssignee, User, Workflow,
                      WorkflowInstance, WorkflowInstanceStage, WorkflowVersion, utcnow)
from ..services import requests as req_svc
from ..services import workflow as wf
from .common import Page, iso, row, unit_names, user_names

router = APIRouter(tags=["workflow"])


@router.get("/workflow/meta")
def meta(ctx: Ctx = Depends(get_ctx)):
    ctx.require("workflow.view")
    from ..models import OrgUnit, Position
    roles = ctx.db.execute(select(Role.code, Role.name_ar).order_by(Role.name_ar)).all()
    actions = sorted({a for a in ctx.db.execute(select(Authority.action_code)).scalars()})
    positions = ctx.db.execute(select(Position.id, Position.title_ar, OrgUnit.name_ar).join(OrgUnit, OrgUnit.id == Position.org_unit_id)
                               .where(Position.status != "archived").order_by(OrgUnit.name_ar, Position.title_ar)).all()
    return {
        "stage_kinds": wf.STAGE_KINDS, "assignee_modes": {
            "request_owner": "مالك الطلب", "user": "مستخدم محدد", "role": "دور في النظام", "department_manager": "مدير الإدارة",
            "direct_manager": "الرئيس المباشر لمالك الطلب", "authority": "صاحب السلطة (مصفوفة السلطات)", "position": "شاغل منصب"},
        "decisions": wf.DECISIONS, "operators": wf.OPS,
        "condition_fields": {"priority": "الأولوية", "request_type": "نوع الطلب", "confidentiality_rank": "درجة السرية (رقم)",
                             "confidentiality": "رمز درجة السرية", "department_code": "رمز الإدارة",
                             "letter.direction": "اتجاه الخطاب", "letter.recipient_type": "نوع المستلم",
                             "letter.priority": "أولوية الخطاب", "custom.<key>": "حقل مخصص في الطلب"},
        "roles": [{"code": c, "name_ar": n} for c, n in roles], "authority_actions": actions,
        "positions": [{"id": i, "title_ar": t, "unit": u} for i, t, u in positions],
    }


@router.get("/workflows")
def list_workflows(ctx: Ctx = Depends(get_ctx)):
    ctx.require("workflow.view")
    db = ctx.db
    out = []
    for w in db.execute(select(Workflow).order_by(Workflow.name_ar)).scalars():
        v = db.get(WorkflowVersion, w.active_version_id) if w.active_version_id else None
        types = db.execute(select(RequestType.name_ar).where(RequestType.workflow_id == w.id)).scalars().all()
        running = db.execute(select(func.count()).select_from(WorkflowInstance).join(WorkflowVersion, WorkflowVersion.id == WorkflowInstance.workflow_version_id)
                             .where(WorkflowVersion.workflow_id == w.id, WorkflowInstance.status == "running")).scalar()
        nver = db.execute(select(func.count()).select_from(WorkflowVersion).where(WorkflowVersion.workflow_id == w.id)).scalar()
        out.append({**row(w), "active_version_no": v.version_no if v else None, "stage_count": sum(len(s["stages"]) for s in wf.steps_of(v.definition)) if v else 0,
                    "request_types": types, "running_instances": running, "versions": nver})
    return out


@router.get("/workflows/{wid}")
def get_workflow(wid: str, ctx: Ctx = Depends(get_ctx)):
    ctx.require("workflow.view")
    w = ctx.db.get(Workflow, wid)
    if not w:
        raise NotFound()
    vers = ctx.db.execute(select(WorkflowVersion).where(WorkflowVersion.workflow_id == wid).order_by(WorkflowVersion.version_no.desc())).scalars().all()
    names = user_names(ctx.db, [v.created_by for v in vers] + [v.published_by for v in vers])
    usage = {}
    for v in vers:
        usage[v.id] = ctx.db.execute(select(func.count()).select_from(WorkflowInstance).where(WorkflowInstance.workflow_version_id == v.id)).scalar()
    return {**row(w), "versions": [{**row(v), "created_by_name": names.get(v.created_by), "published_by_name": names.get(v.published_by),
                                     "instances": usage[v.id]} for v in vers],
            "request_types": [row(rt) for rt in ctx.db.execute(select(RequestType).where(RequestType.workflow_id == wid)).scalars()]}


class WorkflowIn(BaseModel):
    code: str = Field(min_length=3, max_length=60, pattern=r"^[a-z0-9_]+$")
    name_ar: str = Field(min_length=3)
    name_en: str | None = None
    description: str | None = None
    department_id: str | None = None
    definition: dict = {"steps": []}


@router.post("/workflows")
def create_workflow(body: WorkflowIn, ctx: Ctx = Depends(get_ctx)):
    ctx.require("workflow.create")
    if ctx.db.execute(select(Workflow).where(Workflow.code == body.code)).first():
        raise Conflict("الرمز مستخدم")
    w = Workflow(code=body.code, name_ar=body.name_ar, name_en=body.name_en, description=body.description,
                 department_id=body.department_id, created_by=ctx.uid)
    ctx.db.add(w)
    ctx.db.flush()
    v = WorkflowVersion(workflow_id=w.id, version_no=1, definition=body.definition, status="draft", created_by=ctx.uid, change_note="مسودة أولى")
    ctx.db.add(v)
    ctx.audit("workflow.create", "workflow", w.id, new={"code": body.code})
    ctx.commit()
    return {"id": w.id, "version_id": v.id}


class VersionIn(BaseModel):
    definition: dict | None = None
    change_note: str | None = None
    copy_from_version_id: str | None = None


@router.post("/workflows/{wid}/versions")
def new_version(wid: str, body: VersionIn, ctx: Ctx = Depends(get_ctx)):
    ctx.require("workflow.edit")
    w = ctx.db.get(Workflow, wid)
    if not w:
        raise NotFound()
    if ctx.db.execute(select(WorkflowVersion).where(WorkflowVersion.workflow_id == wid, WorkflowVersion.status == "draft")).first():
        raise Conflict("توجد مسودة إصدار مفتوحة بالفعل لهذا المسار؛ عدّلها أو انشرها")
    src_id = body.copy_from_version_id or w.active_version_id
    src = ctx.db.get(WorkflowVersion, src_id) if src_id else None
    n = (ctx.db.execute(select(func.max(WorkflowVersion.version_no)).where(WorkflowVersion.workflow_id == wid)).scalar() or 0) + 1
    v = WorkflowVersion(workflow_id=wid, version_no=n, definition=body.definition or copy.deepcopy(src.definition if src else {"steps": []}),
                        status="draft", created_by=ctx.uid, change_note=body.change_note)
    ctx.db.add(v)
    ctx.db.flush()
    ctx.audit("workflow.version_create", "workflow", wid, new={"version": n})
    ctx.commit()
    return row(v)


@router.put("/workflows/{wid}/versions/{vid}")
def save_version(wid: str, vid: str, body: VersionIn, ctx: Ctx = Depends(get_ctx)):
    ctx.require("workflow.edit")
    v = ctx.db.get(WorkflowVersion, vid)
    if not v or v.workflow_id != wid:
        raise NotFound()
    if v.status != "draft":
        raise Conflict("الإصدارات المنشورة غير قابلة للتعديل؛ أنشئ إصدارًا جديدًا (الطلبات الجارية تحتفظ بإصدارها)")
    if body.definition is not None:
        v.definition = body.definition
    if body.change_note is not None:
        v.change_note = body.change_note
    ctx.audit("workflow.version_save", "workflow_version", vid)
    ctx.commit()
    return {**row(v), "errors": wf.validate_definition(v.definition)}


@router.delete("/workflows/{wid}/versions/{vid}")
def discard_draft(wid: str, vid: str, ctx: Ctx = Depends(get_ctx)):
    """Only an unpublished draft that no request ever ran on can be discarded; published versions are history."""
    ctx.require("workflow.edit")
    v = ctx.db.get(WorkflowVersion, vid)
    if not v or v.workflow_id != wid:
        raise NotFound()
    if v.status != "draft":
        raise Conflict("لا يمكن حذف إصدار منشور أو متقاعد")
    if ctx.db.execute(select(WorkflowInstance.id).where(WorkflowInstance.workflow_version_id == vid)).first():
        raise Conflict("هذا الإصدار استُخدم في طلبات")
    ctx.db.delete(v)
    ctx.audit("workflow.version_discard", "workflow", wid, old={"version_no": v.version_no})
    ctx.commit()
    return {"ok": True}


@router.post("/workflows/{wid}/versions/{vid}/validate")
def validate_version(wid: str, vid: str, ctx: Ctx = Depends(get_ctx)):
    ctx.require("workflow.view")
    v = ctx.db.get(WorkflowVersion, vid)
    if not v or v.workflow_id != wid:
        raise NotFound()
    return {"errors": wf.validate_definition(v.definition)}


@router.post("/workflows/{wid}/versions/{vid}/publish")
def publish_version(wid: str, vid: str, ctx: Ctx = Depends(get_ctx)):
    ctx.require("workflow.publish")
    w = ctx.db.get(Workflow, wid)
    v = ctx.db.get(WorkflowVersion, vid)
    if not w or not v or v.workflow_id != wid:
        raise NotFound()
    if v.status != "draft":
        raise Conflict("هذا الإصدار منشور بالفعل أو متقاعد")
    errs = wf.validate_definition(v.definition)
    if errs:
        raise Validation("لا يمكن نشر مسار غير صالح", errs)
    old = w.active_version_id
    if old:
        prev = ctx.db.get(WorkflowVersion, old)
        prev.status = "retired"
    v.status, v.published_by, v.published_at = "active", ctx.uid, utcnow()
    w.active_version_id = v.id
    ctx.audit("workflow.publish", "workflow", wid, old={"active_version": old}, new={"active_version": v.id, "version_no": v.version_no})
    ctx.commit()
    return {"ok": True, "note": "الطلبات الجارية تكمل على الإصدار الذي بدأت عليه؛ الطلبات الجديدة تستخدم هذا الإصدار"}


class ActiveIn(BaseModel):
    is_active: bool


@router.post("/workflows/{wid}/active")
def set_active(wid: str, body: ActiveIn, ctx: Ctx = Depends(get_ctx)):
    ctx.require("workflow.publish")
    w = ctx.db.get(Workflow, wid)
    if not w:
        raise NotFound()
    w.is_active = body.is_active
    ctx.audit("workflow.activate" if body.is_active else "workflow.deactivate", "workflow", wid)
    ctx.commit()
    return {"ok": True}


class RequestTypeIn(BaseModel):
    code: str | None = Field(default=None, pattern=r"^[a-z0-9_]+$")
    name_ar: str
    name_en: str | None = None
    category: str = "administrative"
    workflow_id: str | None = None
    numbering_key: str = "REQ"
    closure_rules: dict = {}
    fields_schema: list = []
    is_active: bool = True


@router.post("/request-types")
def create_request_type(body: RequestTypeIn, ctx: Ctx = Depends(get_ctx)):
    ctx.require("workflow.create")
    if not body.code:
        raise Validation("الرمز مطلوب")
    rt = RequestType(**body.model_dump())
    ctx.db.add(rt)
    ctx.db.flush()
    ctx.audit("request_type.create", "request_type", rt.id, new=body.model_dump())
    ctx.commit()
    return row(rt)


@router.put("/request-types/{tid}")
def update_request_type(tid: str, body: RequestTypeIn, ctx: Ctx = Depends(get_ctx)):
    ctx.require("workflow.edit")
    rt = ctx.db.get(RequestType, tid)
    if not rt:
        raise NotFound()
    old = row(rt)
    data = body.model_dump()
    data.pop("code", None)
    for k, v in data.items():
        setattr(rt, k, v)
    ctx.audit("request_type.update", "request_type", tid, old=old, new=data)
    ctx.commit()
    return row(rt)


# --------------------------------------------------------------- decisions --
class ActIn(BaseModel):
    decision: str
    comment: str | None = Field(default=None, max_length=5000)
    forward_to: str | None = None


@router.post("/workflow/stages/{sid}/act")
def act(sid: str, body: ActIn, ctx: Ctx = Depends(get_ctx)):
    st = ctx.db.get(WorkflowInstanceStage, sid)
    if not st:
        raise NotFound()
    req = ctx.db.get(Request, st.request_id)
    if not req_svc.can_view_request(ctx, req):
        raise NotFound()
    wf.act(ctx.db, ctx, sid, body.decision, body.comment, body.forward_to)
    if body.decision == "approved":
        from .letters import auto_issue_after_approval
        auto_issue_after_approval(ctx.db, ctx, req)
    ctx.commit()
    return {"ok": True, "request_status": req.status}


@router.get("/workflow/stages/{sid}/forward-candidates")
def forward_candidates(sid: str, ctx: Ctx = Depends(get_ctx)):
    st = ctx.db.get(WorkflowInstanceStage, sid)
    if not st or ctx.uid not in wf.stage_assignees(ctx.db, st):
        raise NotFound()
    req = ctx.db.get(Request, st.request_id)
    from ..core.context import Ctx as C, load_user_context
    perm = "workflow.review" if st.kind == "review" else "workflow.approve"
    out = []
    for u in ctx.db.execute(select(User).where(User.status == "active", User.is_service_account.is_(False), User.id != ctx.uid)).scalars():
        c = load_user_context(C(db=ctx.db, user=u))
        if c.can(perm, req.department_id) if req.department_id else c.can_any_scope(perm):
            out.append({"id": u.id, "name": u.display_name})
    return out


# -------------------------------------------------------------- review box --
def _stage_items(ctx: Ctx, stages: list[WorkflowInstanceStage]) -> list[dict]:
    db = ctx.db
    reqs = {r.id: r for r in db.execute(select(Request).where(Request.id.in_([s.request_id for s in stages]))).scalars()} if stages else {}
    users = user_names(db, [r.owner_user_id for r in reqs.values()])
    units = unit_names(db, [r.department_id for r in reqs.values()])
    types = {t.id: t.name_ar for t in db.execute(select(RequestType)).scalars()}
    now = utcnow()
    out = []
    for s in stages:
        r = reqs.get(s.request_id)
        if not r:
            continue
        blocked = db.execute(select(Task.id).where(Task.stage_instance_id == s.id, Task.status == "blocked")).first() is not None
        mine = s.status == "active" and ctx.uid in wf.stage_assignees(db, s)
        out.append({"stage_id": s.id, "stage": s.name_ar, "kind": s.kind, "status": s.status, "iteration": s.iteration,
                    "started_at": iso(s.started_at), "due_at": iso(s.due_at), "completed_at": iso(s.completed_at),
                    "overdue": bool(s.due_at and s.status == "active" and s.due_at < now), "awaiting_clarification": blocked,
                    "assigned_to_me": mine, "decision": s.decision, "decisions": list(wf.DECISIONS.get(s.kind, ())) if mine else [],
                    "request": {"id": r.id, "request_number": r.request_number, "title": r.title, "priority": r.priority,
                                "status": r.status, "type": types.get(r.request_type_id), "owner": users.get(r.owner_user_id),
                                "department": units.get(r.department_id)}})
    return out


def _my_active_stage_ids(ctx: Ctx, kinds: tuple[str, ...]) -> list[str]:
    return list(ctx.db.execute(select(WorkflowInstanceStage.id).join(Task, Task.stage_instance_id == WorkflowInstanceStage.id)
                               .join(TaskAssignee, TaskAssignee.task_id == Task.id).where(
        WorkflowInstanceStage.status == "active", WorkflowInstanceStage.kind.in_(kinds),
        TaskAssignee.user_id == ctx.uid, TaskAssignee.is_active.is_(True))).scalars())


def _box(ctx: Ctx, kinds: tuple[str, ...], tab: str, page: Page) -> dict:
    db = ctx.db
    if tab in ("pending", "under_review"):
        ids = _my_active_stage_ids(ctx, kinds)
        stages = list(db.execute(select(WorkflowInstanceStage).where(WorkflowInstanceStage.id.in_(ids))
                                 .order_by(WorkflowInstanceStage.due_at.is_(None), WorkflowInstanceStage.due_at)).scalars()) if ids else []
        items = _stage_items(ctx, stages)
        items = [i for i in items if i["awaiting_clarification"] == (tab == "under_review")]
        total = len(items)
        items = items[(page.page - 1) * page.size: page.page * page.size]
        return page.wrap(items, total)
    decision_map = {"returned": ("returned",), "reviewed": ("reviewed",), "rejected": ("rejected",), "approved": ("approved",),
                    "forwarded": ("forwarded",), "history": None}
    if tab == "forwarded_for_approval":
        stmt = select(WorkflowInstanceStage).where(WorkflowInstanceStage.status == "active",
                                                   WorkflowInstanceStage.kind.in_(("approval", "executive_approval")),
                                                   WorkflowInstanceStage.request_id.in_(select(Approval.request_id).where(
                                                       Approval.actor_id == ctx.uid, Approval.decision == "reviewed")))
    elif tab == "completed":
        stmt = select(WorkflowInstanceStage).join(Approval, Approval.stage_instance_id == WorkflowInstanceStage.id).where(
            Approval.actor_id == ctx.uid, WorkflowInstanceStage.kind.in_(kinds),
            WorkflowInstanceStage.request_id.in_(select(Request.id).where(Request.status.in_(("closed", "pending_closure")))))
    else:
        decs = decision_map.get(tab)
        stmt = select(WorkflowInstanceStage).join(Approval, Approval.stage_instance_id == WorkflowInstanceStage.id).where(
            Approval.actor_id == ctx.uid, WorkflowInstanceStage.kind.in_(kinds))
        if decs:
            stmt = stmt.where(Approval.decision.in_(decs))
    rows, total = page.apply(db, stmt.distinct().order_by(WorkflowInstanceStage.created_at.desc()))
    return page.wrap(_stage_items(ctx, [r[0] for r in rows]), total)


@router.get("/review-box")
def review_box(ctx: Ctx = Depends(get_ctx), tab: str = "pending", page: Page = Depends()):
    """Pending Review / Under Review / Returned / Reviewed / Rejected / Forwarded / Forwarded for Approval / Completed."""
    data = _box(ctx, ("review", "approval"), tab, page)
    counts = {"pending": 0, "under_review": 0}
    for i in _stage_items(ctx, list(ctx.db.execute(select(WorkflowInstanceStage).where(
            WorkflowInstanceStage.id.in_(_my_active_stage_ids(ctx, ("review", "approval"))))).scalars())):
        counts["under_review" if i["awaiting_clarification"] else "pending"] += 1
    data["counts"] = counts
    return data


@router.get("/executive-approvals")
def executive_box(ctx: Ctx = Depends(get_ctx), tab: str = "pending", page: Page = Depends()):
    """Pending / Approved / Rejected / Returned / History for executive approval stages assigned to the caller."""
    data = _box(ctx, ("executive_approval",), tab, page)
    data["pending_count"] = len(_my_active_stage_ids(ctx, ("executive_approval",)))
    return data
