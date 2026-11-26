"""Dynamic workflow engine.

A WorkflowVersion definition is a list of *steps*; a step is either one stage or a
parallel block ({"parallel": [stage, ...], "join": "all"|"any"}). Each request is
pinned to the version it started on, so editing/publishing a workflow never alters
running requests or past decisions.

Supported: sequential, parallel (join all/any), conditional stages (skipped with a
recorded reason when their condition is false) and rework (return to an earlier
stage; a new iteration is created, earlier iterations stay in history).
"""
from __future__ import annotations

from datetime import timedelta
from typing import Callable

from sqlalchemy import or_, select

from ..core import signals
from ..core.context import Ctx, OrgTree
from ..core.errors import AppError, Conflict, Forbidden, NotFound, Validation
from ..core.numbering import next_number
from ..models import (ArchiveRecord, Approval, ConfidentialityLevel, DispatchRecord, Document, Employee, Letter,
                      OrgRelation, OrgUnit, Request, RequestType, Role, Task, TaskAssignee, User, UserRole, Workflow,
                      WorkflowInstance, WorkflowInstanceStage, WorkflowVersion, utcnow)
from . import authority as auth_svc

STAGE_KINDS = {
    "task": "مهمة تنفيذية", "review": "مراجعة", "approval": "اعتماد", "executive_approval": "اعتماد المدير التنفيذي",
    "issuance": "إصدار رسمي", "dispatch": "إرسال وتسليم", "archive": "أرشفة",
}
ASSIGNEE_MODES = ("request_owner", "user", "role", "department_manager", "direct_manager", "authority", "position")
DECISIONS = {
    "task": ("completed", "returned"),
    "review": ("reviewed", "returned", "rejected", "forwarded", "clarification_requested"),
    "approval": ("approved", "returned", "rejected", "forwarded", "clarification_requested"),
    "executive_approval": ("approved", "returned", "rejected", "clarification_requested"),
    "issuance": ("completed", "returned"),
    "dispatch": ("completed",),
    "archive": ("completed",),
}
COMPLETING = ("completed", "reviewed", "approved")
OPS = ("eq", "ne", "in", "not_in", "gt", "gte", "lt", "lte", "exists", "truthy")

# hooks: request_type_code -> fn(db, request, outcome) ; outcome in completed|rejected|cancelled
HOOKS: dict[str, Callable] = {}


def hook(code: str):
    def deco(fn):
        HOOKS[code] = fn
        return fn
    return deco


# ------------------------------------------------------------ definition ----
def steps_of(defn: dict) -> list[dict]:
    """Normalise to [{"index", "key", "join", "stages": [stage, ...]}]."""
    out = []
    for i, st in enumerate((defn or {}).get("steps", [])):
        if "parallel" in st:
            out.append({"index": i, "key": st.get("key") or f"p{i}", "join": st.get("join", "all"), "stages": st["parallel"]})
        else:
            out.append({"index": i, "key": st["key"], "join": "all", "stages": [st]})
    return out


def stage_def(defn: dict, key: str) -> tuple[dict, dict] | tuple[None, None]:
    for step in steps_of(defn):
        for s in step["stages"]:
            if s["key"] == key:
                return step, s
    return None, None


def _validate_cond(c, path, errs):
    if c is None:
        return
    if not isinstance(c, dict):
        errs.append(f"{path}: الشرط يجب أن يكون كائنًا")
        return
    if "all" in c or "any" in c:
        for j, sub in enumerate(c.get("all") or c.get("any") or []):
            _validate_cond(sub, f"{path}.{j}", errs)
        return
    if "field" not in c or c.get("op") not in OPS:
        errs.append(f"{path}: الشرط يحتاج field و op صالح ({', '.join(OPS)})")


def validate_definition(defn: dict) -> list[str]:
    errs: list[str] = []
    steps = steps_of(defn)
    if not steps:
        return ["يجب أن يحتوي المسار على مرحلة واحدة على الأقل"]
    seen: list[str] = []
    for step in steps:
        if not step["stages"]:
            errs.append(f"الخطوة {step['index'] + 1} فارغة")
        if step["join"] not in ("all", "any"):
            errs.append(f"نوع الدمج غير صالح في الخطوة {step['index'] + 1}")
        for s in step["stages"]:
            k = s.get("key")
            if not k or not isinstance(k, str):
                errs.append("كل مرحلة تحتاج مفتاحًا (key)")
                continue
            if k in seen:
                errs.append(f"المفتاح {k} مكرر")
            if s.get("kind") not in STAGE_KINDS:
                errs.append(f"{k}: نوع المرحلة غير صالح")
            if not s.get("name_ar"):
                errs.append(f"{k}: اسم المرحلة مطلوب")
            a = s.get("assignee") or {}
            if a.get("mode") not in ASSIGNEE_MODES:
                errs.append(f"{k}: طريقة تحديد المسؤول غير صالحة")
            if a.get("mode") == "role" and not (a.get("role") or a.get("roles")):
                errs.append(f"{k}: حدد الدور")
            if a.get("mode") == "authority" and not (a.get("action") or s.get("authority_action")):
                errs.append(f"{k}: حدد رمز السلطة")
            if a.get("mode") == "user" and not a.get("user_id"):
                errs.append(f"{k}: حدد المستخدم")
            if a.get("mode") == "position" and not a.get("position_id"):
                errs.append(f"{k}: حدد المنصب")
            rw = s.get("rework_to")
            if rw and rw not in seen:
                errs.append(f"{k}: مرحلة الإرجاع ({rw}) يجب أن تكون مرحلة سابقة")
            _validate_cond(s.get("condition"), f"{k}.condition", errs)
        seen += [s.get("key") for s in step["stages"] if s.get("key")]
    return errs


# ------------------------------------------------------------- conditions ---
def request_facts(db, req: Request) -> dict:
    rt = db.get(RequestType, req.request_type_id)
    lvl = db.get(ConfidentialityLevel, req.confidentiality_level_id) if req.confidentiality_level_id else None
    unit = db.get(OrgUnit, req.department_id) if req.department_id else None
    letter = db.execute(select(Letter).where(Letter.request_id == req.id)).scalars().first()
    facts = {
        "priority": req.priority, "request_type": rt.code if rt else None,
        "confidentiality_rank": lvl.rank if lvl else 1, "confidentiality": lvl.code if lvl else None,
        "department_code": unit.code if unit else None,
        "letter.direction": letter.direction if letter else None,
        "letter.recipient_type": letter.recipient_type if letter else None,
        "letter.priority": letter.priority if letter else None,
    }
    for k, v in (req.custom_fields or {}).items():
        facts[f"custom.{k}"] = v
    return facts


def eval_condition(c: dict | None, facts: dict) -> bool:
    if not c:
        return True
    if "all" in c:
        return all(eval_condition(x, facts) for x in c["all"])
    if "any" in c:
        return any(eval_condition(x, facts) for x in c["any"])
    v, op, want = facts.get(c.get("field")), c.get("op"), c.get("value")
    try:
        if op == "eq":
            return v == want
        if op == "ne":
            return v != want
        if op == "in":
            return v in (want or [])
        if op == "not_in":
            return v not in (want or [])
        if op == "exists":
            return v is not None and v != ""
        if op == "truthy":
            return bool(v) and v not in ("false", "0", "no")
        if v is None:
            return False
        fv, fw = float(v), float(want)
        return {"gt": fv > fw, "gte": fv >= fw, "lt": fv < fw, "lte": fv <= fw}[op]
    except (TypeError, ValueError, KeyError):
        return False


# --------------------------------------------------------------- assignees --
def _users_for_employee(db, emp_id: str | None) -> list[str]:
    if not emp_id:
        return []
    return list(db.execute(select(User.id).where(User.employee_id == emp_id, User.status == "active")).scalars())


def _unit_manager_users(db, org: OrgTree, unit_id: str | None) -> list[str]:
    cur = unit_id
    seen = set()
    while cur and cur not in seen:
        seen.add(cur)
        users = _users_for_employee(db, org.manager.get(cur))
        if users:
            return users
        cur = org.parent.get(cur)
    return []


def resolve_assignees(db, org: OrgTree, sdef: dict, req: Request) -> list[str]:
    a = sdef.get("assignee") or {"mode": "request_owner"}
    mode = a.get("mode")
    if mode == "request_owner":
        return [req.owner_user_id]
    if mode == "user":
        u = db.get(User, a.get("user_id"))
        return [u.id] if u and u.status == "active" else []
    if mode == "department_manager":
        return _unit_manager_users(db, org, req.department_id)
    if mode == "direct_manager":
        owner = db.get(User, req.owner_user_id)
        if owner and owner.employee_id:
            rel = db.execute(select(OrgRelation).where(
                OrgRelation.party_a_id == owner.employee_id, OrgRelation.relation_type == "administrative_reporting",
                OrgRelation.status == "active")).scalars().first()
            if rel:
                users = _users_for_employee(db, rel.party_b_id)
                if users:
                    return users
        return _unit_manager_users(db, org, req.department_id)
    if mode == "authority":
        lvl = db.get(ConfidentialityLevel, req.confidentiality_level_id) if req.confidentiality_level_id else None
        return auth_svc.holders(db, org, a.get("action") or sdef.get("authority_action"), req.department_id, lvl.rank if lvl else None)
    if mode == "position":
        from datetime import date
        from ..models import EmployeePosition
        today = date.today()
        emps = db.execute(select(EmployeePosition.employee_id).where(
            EmployeePosition.position_id == a.get("position_id"), EmployeePosition.start_date <= today,
            or_(EmployeePosition.end_date.is_(None), EmployeePosition.end_date >= today))).scalars().all()
        out: list[str] = []
        for e in emps:
            out += _users_for_employee(db, e)
        return out
    if mode == "role":
        codes = a.get("roles") or [a.get("role")]
        role_ids = list(db.execute(select(Role.id).where(Role.code.in_([c for c in codes if c]))).scalars())
        if not role_ids:
            return []
        out = []
        now = utcnow()
        for ur in db.execute(select(UserRole).where(
                UserRole.role_id.in_(role_ids), or_(UserRole.valid_until.is_(None), UserRole.valid_until > now))).scalars():
            if a.get("scope") == "request_department" and ur.scope == "department":
                if req.department_id is None or req.department_id not in (org.subtree(ur.scope_org_unit_id) if ur.include_subunits else {ur.scope_org_unit_id}):
                    continue
            u = db.get(User, ur.user_id)
            if u and u.status == "active" and u.id not in out:
                out.append(u.id)
        return out
    return []


# ----------------------------------------------------------------- runtime --
def _version(db, inst: WorkflowInstance) -> WorkflowVersion:
    return db.get(WorkflowVersion, inst.workflow_version_id)


def start(db, ctx: Ctx, req: Request) -> WorkflowInstance:
    rt = db.get(RequestType, req.request_type_id)
    if not rt or not rt.workflow_id:
        raise Validation("لا يوجد مسار عمل مرتبط بنوع الطلب؛ يرجى ربطه من إعدادات مسارات العمل")
    wf = db.get(Workflow, rt.workflow_id)
    if not wf or not wf.is_active or not wf.active_version_id:
        raise Validation("مسار العمل المرتبط غير مفعل أو لا يملك إصدارًا معتمدًا")
    inst = WorkflowInstance(request_id=req.id, workflow_version_id=wf.active_version_id, status="running", current_step=-1)
    db.add(inst)
    db.flush()
    req.current_instance_id = inst.id
    req.status = "in_progress"
    v = db.get(WorkflowVersion, wf.active_version_id)
    signals.activity(db, "request", req.id, "workflow_started",
                     f"بدء مسار العمل «{wf.name_ar}» (الإصدار {v.version_no})", ctx.uid, request_id=req.id)
    _advance(db, ctx, inst, req, -1)
    return inst


def _advance(db, ctx: Ctx, inst: WorkflowInstance, req: Request, from_step: int, iteration_bump: dict | None = None) -> None:
    defn = _version(db, inst).definition
    steps = steps_of(defn)
    facts = request_facts(db, req)
    i = from_step + 1
    while i < len(steps):
        step = steps[i]
        active = 0
        for sdef in step["stages"]:
            it = _next_iteration(db, inst.id, sdef["key"])
            if not eval_condition(sdef.get("condition"), facts):
                db.add(WorkflowInstanceStage(
                    instance_id=inst.id, request_id=req.id, step_index=i, stage_key=sdef["key"], iteration=it,
                    name_ar=sdef["name_ar"], name_en=sdef.get("name_en"), kind=sdef["kind"],
                    parallel_group=step["key"] if len(step["stages"]) > 1 else None, status="skipped",
                    skip_reason="الشرط غير متحقق", completed_at=utcnow()))
                signals.activity(db, "request", req.id, "stage_skipped", f"تخطي مرحلة «{sdef['name_ar']}» (الشرط غير متحقق)",
                                 None, request_id=req.id, stage_key=sdef["key"])
                continue
            _activate(db, ctx, inst, req, step, sdef, it)
            active += 1
        if active:
            inst.current_step = i
            return
        i += 1
    _finish(db, ctx, inst, req, "completed")


def _next_iteration(db, inst_id: str, key: str) -> int:
    prev = db.execute(select(WorkflowInstanceStage.iteration).where(
        WorkflowInstanceStage.instance_id == inst_id, WorkflowInstanceStage.stage_key == key
    ).order_by(WorkflowInstanceStage.iteration.desc()).limit(1)).scalar()
    return (prev or 0) + 1


def _activate(db, ctx: Ctx, inst: WorkflowInstance, req: Request, step: dict, sdef: dict, iteration: int) -> WorkflowInstanceStage:
    org = ctx.org
    users = resolve_assignees(db, org, sdef, req)
    fallback_note = None
    if not users:
        users = _unit_manager_users(db, org, req.department_id) or [req.owner_user_id]
        fallback_note = "لم يتم العثور على مسؤول مطابق لقاعدة المرحلة؛ تم الإسناد مؤقتًا لمدير الإدارة/مالك الطلب"
    now = utcnow()
    sla = sdef.get("sla_hours")
    stage = WorkflowInstanceStage(
        instance_id=inst.id, request_id=req.id, step_index=step["index"], stage_key=sdef["key"], iteration=iteration,
        name_ar=sdef["name_ar"], name_en=sdef.get("name_en"), kind=sdef["kind"],
        parallel_group=step["key"] if len(step["stages"]) > 1 else None, status="active",
        assigned_user_id=users[0] if len(users) == 1 else None, assigned_unit_id=req.department_id,
        started_at=now, due_at=now + timedelta(hours=sla) if sla else None, expected_hours=sla)
    db.add(stage)
    db.flush()
    task = Task(task_number=next_number(db, "TSK"), request_id=req.id, stage_instance_id=stage.id,
                title=f"{sdef['name_ar']} — {req.title}"[:500], description=sdef.get("instructions"),
                status="assigned", priority=req.priority, department_id=req.department_id, start_at=now,
                due_at=stage.due_at, is_required=sdef.get("required", True), source="workflow", created_by=None)
    db.add(task)
    db.flush()
    for u in users:
        db.add(TaskAssignee(task_id=task.id, user_id=u, role="responsible", assigned_by=None))
    names = ", ".join(n for n in db.execute(select(User.display_name).where(User.id.in_(users))).scalars())
    signals.activity(db, "request", req.id, "stage_activated",
                     f"بدء مرحلة «{sdef['name_ar']}»" + (f" (دورة {iteration})" if iteration > 1 else "") + f" — المسؤول: {names}",
                     None, request_id=req.id, stage_key=sdef["key"], task_id=task.id, reason=fallback_note)
    ev = {"review": "review.required", "approval": "approval.required", "executive_approval": "approval.required"}.get(sdef["kind"], "task.assigned")
    signals.notify(db, users, ev, f"{STAGE_KINDS.get(sdef['kind'], 'مهمة')}: {req.title}",
                   f"الطلب {req.request_number} — مرحلة «{sdef['name_ar']}»", link=f"/requests/{req.id}",
                   entity_type="request", entity_id=req.id, priority="high" if req.priority in ("high", "urgent") else "normal")
    signals.emit(db, "request.stage_activated", {"request_id": req.id, "request_number": req.request_number,
                                                  "stage_key": sdef["key"], "stage_id": stage.id, "task_id": task.id,
                                                  "assignees": users})
    signals.emit(db, "task.created", task_payload(db, task))
    _sync_letter(db, req, "activated", sdef["kind"])
    return stage


def _finish(db, ctx: Ctx, inst: WorkflowInstance, req: Request, outcome: str) -> None:
    inst.status = outcome
    inst.completed_at = utcnow()
    if outcome == "completed":
        req.status = "pending_closure"
        msg = "اكتمل مسار العمل؛ الطلب جاهز للإغلاق بعد التحقق من قائمة الإغلاق"
    elif outcome == "rejected":
        req.status = "rejected"
        msg = "تم رفض الطلب وإنهاء مسار العمل"
    else:
        req.status = "cancelled"
        msg = "تم إلغاء مسار العمل"
    signals.activity(db, "request", req.id, f"workflow_{outcome}", msg, ctx.uid, request_id=req.id)
    signals.notify(db, [req.owner_user_id], "request.closed" if outcome == "completed" else "request.rejected",
                   f"{req.request_number}: {msg}", link=f"/requests/{req.id}", entity_type="request", entity_id=req.id)
    signals.emit(db, f"request.workflow_{outcome}", {"request_id": req.id, "request_number": req.request_number})
    rt = db.get(RequestType, req.request_type_id)
    fn = HOOKS.get(rt.code) if rt else None
    if fn:
        fn(db, ctx, req, outcome)


def _stage_tasks(db, stage_id: str) -> list[Task]:
    return list(db.execute(select(Task).where(Task.stage_instance_id == stage_id)).scalars())


def _close_stage_tasks(db, stage: WorkflowInstanceStage, status: str) -> None:
    now = utcnow()
    for t in _stage_tasks(db, stage.id):
        if t.status not in ("completed", "cancelled"):
            t.status = status
            if status == "completed":
                t.completed_at, t.progress = now, 100
            for ta in db.execute(select(TaskAssignee).where(TaskAssignee.task_id == t.id, TaskAssignee.is_active.is_(True))).scalars():
                ta.is_active, ta.ended_at = False, now  # participation ends -> no lingering document access
            signals.emit(db, "task.updated", task_payload(db, t))


def stage_assignees(db, stage: WorkflowInstanceStage) -> list[str]:
    ids: list[str] = []
    for t in _stage_tasks(db, stage.id):
        ids += list(db.execute(select(TaskAssignee.user_id).where(TaskAssignee.task_id == t.id, TaskAssignee.is_active.is_(True))).scalars())
    return ids


def act(db, ctx: Ctx, stage_id: str, decision: str, comment: str | None = None, forward_to: str | None = None,
        system: bool = False) -> WorkflowInstanceStage:
    stage = db.get(WorkflowInstanceStage, stage_id)
    if not stage:
        raise NotFound()
    req = db.get(Request, stage.request_id)
    inst = db.get(WorkflowInstance, stage.instance_id)
    if stage.status != "active" or inst.status != "running":
        raise Conflict("هذه المرحلة ليست نشطة")
    step, sdef = stage_def(_version(db, inst).definition, stage.stage_key)
    if decision not in DECISIONS.get(stage.kind, ()):
        raise Validation("قرار غير مسموح في هذا النوع من المراحل", {"allowed": DECISIONS.get(stage.kind)})
    authority_id = None
    if not system:
        if ctx.uid not in stage_assignees(db, stage):
            ctx.deny("workflow:not_assignee", "workflow_stage", stage.id)
            raise Forbidden("هذه المرحلة ليست مسندة إليك")
        if stage.kind == "review":
            ctx.require("workflow.review", req.department_id, "workflow_stage", stage.id) if req.department_id else ctx.require("workflow.review")
        if stage.kind in ("approval", "executive_approval"):
            perm = "workflow.reject" if decision == "rejected" else ("workflow.approve" if decision == "approved" else "workflow.review")
            if req.department_id:
                ctx.require(perm, req.department_id, "workflow_stage", stage.id)
            else:
                ctx.require(perm)
            action = sdef.get("authority_action")
            if action and decision in ("approved", "rejected"):
                lvl = db.get(ConfidentialityLevel, req.confidentiality_level_id) if req.confidentiality_level_id else None
                a = auth_svc.find_authority(ctx, action, req.department_id, lvl.rank if lvl else None)
                if a is None:
                    ctx.deny(f"authority:{action}", "workflow_stage", stage.id, "no formal authority")
                    raise Forbidden("لا توجد لديك سلطة اعتماد رسمية سارية لهذا الإجراء في مصفوفة السلطات",
                                    "authority_required", {"action_code": action})
                authority_id = a.id
        _check_prerequisites(db, stage, req, decision)
    if decision in ("returned", "rejected", "clarification_requested", "forwarded") and not (comment or "").strip():
        raise Validation("يجب كتابة السبب / الملاحظة")

    db.add(Approval(request_id=req.id, stage_instance_id=stage.id, kind=stage.kind, decision=decision,
                    actor_id=ctx.uid, authority_id=authority_id, comment=comment))
    label = {"completed": "إنجاز", "reviewed": "مراجعة واعتماد للمرحلة التالية", "approved": "اعتماد",
             "returned": "إرجاع للتعديل", "rejected": "رفض", "forwarded": "تحويل لمراجع آخر",
             "clarification_requested": "طلب إيضاح"}[decision]
    signals.activity(db, "request", req.id, f"stage_{decision}", f"{label} — مرحلة «{stage.name_ar}»", ctx.uid,
                     request_id=req.id, stage_key=stage.stage_key, reason=comment)
    ctx.audit(f"workflow.{decision}", "workflow_stage", stage.id, new={"request": req.request_number, "stage": stage.stage_key,
                                                                     "authority_id": authority_id}, reason=comment)

    if decision == "clarification_requested":
        for t in _stage_tasks(db, stage.id):
            t.status, t.block_reason = "blocked", comment
        signals.notify(db, [req.owner_user_id], "request.returned", f"طلب إيضاح: {req.title}", comment,
                       link=f"/requests/{req.id}", entity_type="request", entity_id=req.id)
        return stage
    if decision == "forwarded":
        _forward(db, ctx, stage, req, forward_to)
        return stage

    now = utcnow()
    stage.decision, stage.decision_by, stage.decision_reason = decision, ctx.uid, comment
    stage.completed_at = now
    if decision in COMPLETING:
        stage.status = "completed"
        _close_stage_tasks(db, stage, "completed")
        _sync_letter(db, req, decision, stage.kind, ctx.uid)
        siblings = _step_stages(db, inst.id, stage.step_index)
        active_siblings = [s for s in siblings if s.status == "active" and s.id != stage.id]
        if step["join"] == "any":
            for s in active_siblings:
                s.status, s.skip_reason, s.completed_at = "cancelled", "اكتمل فرع موازٍ (دمج: أي فرع)", now
                _close_stage_tasks(db, s, "cancelled")
            active_siblings = []
        if not active_siblings:
            _advance(db, ctx, inst, req, stage.step_index)
    elif decision == "returned":
        stage.status = "returned"
        _close_stage_tasks(db, stage, "cancelled")
        for s in _step_stages(db, inst.id, stage.step_index):
            if s.status == "active":
                s.status, s.completed_at, s.skip_reason = "cancelled", now, "أُرجع الطلب للتعديل"
                _close_stage_tasks(db, s, "cancelled")
        target = sdef.get("rework_to")
        if target:
            tstep, _ = stage_def(_version(db, inst).definition, target)
            tindex = tstep["index"]
        else:
            tindex = max(0, stage.step_index - 1)
        _sync_letter(db, req, "returned", stage.kind)
        signals.notify(db, [req.owner_user_id], "request.returned", f"أعيد للتعديل: {req.title}", comment,
                       link=f"/requests/{req.id}", entity_type="request", entity_id=req.id, exclude=ctx.uid)
        _advance(db, ctx, inst, req, tindex - 1)
    elif decision == "rejected":
        stage.status = "rejected"
        _close_stage_tasks(db, stage, "cancelled")
        for s in _step_stages(db, inst.id, stage.step_index):
            if s.status == "active":
                s.status, s.completed_at = "cancelled", now
                _close_stage_tasks(db, s, "cancelled")
        _sync_letter(db, req, "rejected", stage.kind)
        _finish(db, ctx, inst, req, "rejected")
    return stage


def _step_stages(db, inst_id: str, step_index: int) -> list[WorkflowInstanceStage]:
    return list(db.execute(select(WorkflowInstanceStage).where(
        WorkflowInstanceStage.instance_id == inst_id, WorkflowInstanceStage.step_index == step_index)).scalars())


def _forward(db, ctx: Ctx, stage: WorkflowInstanceStage, req: Request, forward_to: str | None) -> None:
    target = db.get(User, forward_to) if forward_to else None
    if not target or target.status != "active" or target.id == ctx.uid:
        raise Validation("اختر مراجعًا صالحًا للتحويل")
    from ..core.context import Ctx as _C, load_user_context
    tctx = load_user_context(_C(db=db, user=target))
    perm = "workflow.review" if stage.kind == "review" else "workflow.approve"
    ok = tctx.can(perm, req.department_id) if req.department_id else tctx.can_any_scope(perm)
    if not ok:
        raise Validation("المستخدم المحدد لا يملك صلاحية المراجعة/الاعتماد في نطاق هذا الطلب")
    now = utcnow()
    for t in _stage_tasks(db, stage.id):
        for ta in db.execute(select(TaskAssignee).where(TaskAssignee.task_id == t.id, TaskAssignee.is_active.is_(True))).scalars():
            ta.is_active, ta.ended_at = False, now
        db.add(TaskAssignee(task_id=t.id, user_id=target.id, role="responsible", assigned_by=ctx.uid))
    stage.assigned_user_id = target.id
    signals.notify(db, [target.id], "review.required", f"تم تحويل مرحلة إليك: {req.title}", f"مرحلة «{stage.name_ar}»",
                   link=f"/requests/{req.id}", entity_type="request", entity_id=req.id)


def _check_prerequisites(db, stage: WorkflowInstanceStage, req: Request, decision: str) -> None:
    if decision not in COMPLETING:
        return
    letter = db.execute(select(Letter).where(Letter.request_id == req.id)).scalars().first()
    if stage.kind == "task" and letter and letter.direction in ("outgoing", "internal") and letter.status in ("draft", "returned"):
        doc = db.get(Document, letter.document_id)
        if not doc or not doc.current_version_id:
            raise Validation("ارفع مسودة الخطاب قبل إنهاء مرحلة الإعداد")
    if stage.kind == "issuance":
        if letter and letter.direction == "outgoing" and letter.status not in ("issued", "dispatched", "delivered", "archived"):
            raise Validation("يجب إصدار الخطاب رسميًا (منح رقم الصادر) قبل إنهاء مرحلة الإصدار")
    if stage.kind == "dispatch":
        if letter:
            ok = db.execute(select(DispatchRecord.id).where(DispatchRecord.letter_id == letter.id,
                                                            DispatchRecord.status.in_(("sent", "delivered")))).first()
            if not ok:
                raise Validation("لا يوجد سجل إرسال ناجح لهذا الخطاب بعد")
    if stage.kind == "archive":
        doc_ids = [letter.document_id] if letter else []
        from ..models import RequestDocument
        doc_ids += list(db.execute(select(RequestDocument.document_id).where(
            RequestDocument.request_id == req.id, RequestDocument.link_role == "main")).scalars())
        if doc_ids:
            archived = db.execute(select(ArchiveRecord.id).where(ArchiveRecord.document_id.in_(doc_ids))).first()
            if not archived:
                raise Validation("يجب أرشفة المستند الرئيسي (استكمال بيانات الأرشفة) قبل إنهاء هذه المرحلة")


def complete_system_stage(db, ctx: Ctx, req: Request, kind: str, note: str) -> bool:
    """Auto-complete the active stage of `kind` when the underlying action happened (issue/dispatch/archive)."""
    if not req or not req.current_instance_id:
        return False
    stage = db.execute(select(WorkflowInstanceStage).where(
        WorkflowInstanceStage.instance_id == req.current_instance_id, WorkflowInstanceStage.kind == kind,
        WorkflowInstanceStage.status == "active")).scalars().first()
    if not stage:
        return False
    _check_prerequisites(db, stage, req, "completed")
    act(db, ctx, stage.id, "completed", note, system=True)
    return True


def cancel(db, ctx: Ctx, req: Request, reason: str) -> None:
    if not req.current_instance_id:
        return
    inst = db.get(WorkflowInstance, req.current_instance_id)
    if inst.status != "running":
        return
    for s in db.execute(select(WorkflowInstanceStage).where(WorkflowInstanceStage.instance_id == inst.id,
                                                            WorkflowInstanceStage.status == "active")).scalars():
        s.status, s.completed_at, s.skip_reason = "cancelled", utcnow(), reason
        _close_stage_tasks(db, s, "cancelled")
    _finish(db, ctx, inst, req, "cancelled")


def _sync_letter(db, req: Request, event: str, kind: str, actor: str | None = None) -> None:
    letter = db.execute(select(Letter).where(Letter.request_id == req.id)).scalars().first()
    if not letter:
        return
    if letter.direction == "outgoing":
        if event == "activated" and kind in ("review", "approval", "executive_approval") and letter.status in ("draft", "returned"):
            letter.status = "under_review"
        elif event == "returned":
            letter.status = "returned"
        elif event == "reviewed" and actor:
            letter.reviewed_by = actor
        elif event == "approved":
            letter.status, letter.approved_by = "approved", actor
            doc = db.get(Document, letter.document_id)
            if doc and doc.current_version_id:
                from ..models import DocumentVersion
                v = db.get(DocumentVersion, doc.current_version_id)
                if v:
                    v.approval_status = "approved"
        elif event == "rejected":
            letter.status = "cancelled"
    else:
        if event == "activated" and kind in ("task",) and letter.status == "registered":
            letter.status = "routed"
        elif event == "activated" and kind in ("review", "approval", "executive_approval"):
            letter.status = "under_review"
        elif event in ("completed", "reviewed", "approved") and letter.status in ("routed", "registered"):
            letter.status = "in_progress"


# ----------------------------------------------------------- read models ----
def task_payload(db, t: Task) -> dict:
    assignees = list(db.execute(select(TaskAssignee.user_id).where(TaskAssignee.task_id == t.id, TaskAssignee.is_active.is_(True))).scalars())
    return {"id": t.id, "task_number": t.task_number, "request_id": t.request_id, "title": t.title, "status": t.status,
            "priority": t.priority, "due_at": t.due_at.isoformat() + "Z" if t.due_at else None, "assignees": assignees,
            "parent_task_id": t.parent_task_id, "stage_instance_id": t.stage_instance_id}


def process_view(db, req: Request) -> dict:
    if not req.current_instance_id:
        return {"stages": [], "progress": 0, "workflow": None}
    inst = db.get(WorkflowInstance, req.current_instance_id)
    ver = _version(db, inst)
    wf = db.get(Workflow, ver.workflow_id)
    rows = list(db.execute(select(WorkflowInstanceStage).where(WorkflowInstanceStage.instance_id == inst.id)
                           .order_by(WorkflowInstanceStage.created_at)).scalars())
    latest: dict[str, WorkflowInstanceStage] = {}
    history: dict[str, list] = {}
    for r in rows:
        history.setdefault(r.stage_key, []).append(r)
        if r.stage_key not in latest or r.iteration >= latest[r.stage_key].iteration:
            latest[r.stage_key] = r
    user_ids = {r.assigned_user_id for r in rows if r.assigned_user_id} | {r.decision_by for r in rows if r.decision_by}
    tasks_by_stage: dict[str, list[Task]] = {}
    for t in db.execute(select(Task).where(Task.request_id == req.id, Task.stage_instance_id.is_not(None))).scalars():
        tasks_by_stage.setdefault(t.stage_instance_id, []).append(t)
    assignee_map: dict[str, list[str]] = {}
    for tid, uid in db.execute(select(TaskAssignee.task_id, TaskAssignee.user_id).where(TaskAssignee.is_active.is_(True))):
        assignee_map.setdefault(tid, []).append(uid)
        user_ids.add(uid)
    names = {u.id: u.display_name for u in db.execute(select(User).where(User.id.in_(user_ids))).scalars()} if user_ids else {}
    now = utcnow()
    out, total, done = [], 0.0, 0.0
    for step in steps_of(ver.definition):
        for sdef in step["stages"]:
            r = latest.get(sdef["key"])
            item = {
                "key": sdef["key"], "name_ar": sdef["name_ar"], "name_en": sdef.get("name_en"), "kind": sdef["kind"],
                "step_index": step["index"], "parallel": len(step["stages"]) > 1, "join": step["join"],
                "expected_hours": sdef.get("sla_hours"), "has_condition": bool(sdef.get("condition")),
                "authority_action": sdef.get("authority_action"), "status": "not_started", "iterations": len(history.get(sdef["key"], [])),
            }
            if r:
                tasks = tasks_by_stage.get(r.id, [])
                assignees = sorted({u for t in tasks for u in assignee_map.get(t.id, [])}) or ([r.assigned_user_id] if r.assigned_user_id else [])
                actual = None
                if r.started_at:
                    actual = round(((r.completed_at or now) - r.started_at).total_seconds() / 3600, 1)
                delayed = bool(r.due_at and ((r.completed_at or now) > r.due_at) and r.status in ("active", "completed"))
                item.update({
                    "stage_id": r.id, "status": r.status, "iteration": r.iteration,
                    "assignees": [{"id": u, "name": names.get(u, u)} for u in assignees],
                    "started_at": r.started_at, "due_at": r.due_at, "completed_at": r.completed_at,
                    "actual_hours": actual, "delayed": delayed, "delay_reason": r.delay_reason,
                    "decision": r.decision, "decision_by": names.get(r.decision_by) if r.decision_by else None,
                    "decision_reason": r.decision_reason, "skip_reason": r.skip_reason,
                    "tasks": [{"id": t.id, "task_number": t.task_number, "title": t.title, "status": t.status, "progress": t.progress} for t in tasks],
                    "allowed_decisions": list(DECISIONS.get(r.kind, ())) if r.status == "active" else [],
                })
            if r is not None and r.status in ("skipped", "cancelled"):
                out.append(item)  # shown in the bar but not counted in progress
                continue
            total += 1
            if item["status"] == "completed":
                done += 1
            elif item["status"] == "active":
                ts = item.get("tasks") or []
                if ts:
                    done += sum((t["progress"] or 0) for t in ts) / (100.0 * len(ts)) * 0.9
            out.append(item)
    if inst.status == "completed":
        done = total
    progress = int(round(100 * done / total)) if total else 0
    # next person: first not-started stage after the active ones
    next_info = None
    seen_active = False
    for it in out:
        if it["status"] == "active":
            seen_active = True
        elif seen_active and it["status"] == "not_started":
            step, sdef = stage_def(ver.definition, it["key"])
            from ..core.context import OrgTree as _OT
            cands = resolve_assignees(db, _OT(db), sdef, req) if eval_condition(sdef.get("condition"), request_facts(db, req)) else []
            next_info = {"stage": it["name_ar"], "candidates": [names.get(c) or (db.get(User, c).display_name if db.get(User, c) else c) for c in cands[:5]],
                         "conditional": it["has_condition"]}
            break
    return {"workflow": {"id": wf.id, "name_ar": wf.name_ar, "version_no": ver.version_no, "version_id": ver.id},
            "instance_status": inst.status, "stages": out, "progress": progress, "next": next_info}
