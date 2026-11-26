"""Request lifecycle shared by every module (letters, HR, access-related work, generic requests)."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import or_, select

from ..core import signals
from ..core.context import Ctx
from ..core.errors import Conflict, Validation
from ..core.numbering import next_number
from ..models import (ArchiveRecord, DeliveryRecord, DispatchRecord, Letter, Request, RequestAssignee, RequestClosure,
                      RequestDocument, RequestType, Task, TaskAssignee, WorkflowInstance, utcnow)
from . import workflow as wf

DEFAULT_CLOSURE = {"require_tasks": True, "require_workflow_complete": True}


def create_request(db, ctx: Ctx, *, type_code: str | None = None, type_id: str | None = None, title: str,
                   description: str | None = None, owner_user_id: str | None = None, department_id: str | None = None,
                   priority: str = "normal", deadline: datetime | None = None, confidentiality_level_id: str | None = None,
                   custom_fields: dict | None = None, source: tuple[str, str] | None = None, submit: bool = False,
                   external_ref: str | None = None) -> Request:
    if type_id:
        rt = db.get(RequestType, type_id)
    else:
        rt = db.execute(select(RequestType).where(RequestType.code == type_code)).scalar_one_or_none()
    if not rt or not rt.is_active:
        raise Validation("نوع الطلب غير صالح")
    if priority not in ("low", "normal", "high", "urgent"):
        raise Validation("الأولوية غير صالحة")
    missing = [f.get("label_ar") for f in (rt.fields_schema or []) if f.get("required") and (custom_fields or {}).get(f["key"]) in (None, "")]
    if missing:
        raise Validation("حقول مطلوبة: " + "، ".join(missing))
    if department_id is None and ctx.employee is not None:
        department_id = ctx.employee.primary_org_unit_id
    req = Request(request_number=next_number(db, rt.numbering_key or "REQ"), request_type_id=rt.id, title=title.strip()[:500],
                  description=description, owner_user_id=owner_user_id or ctx.uid, department_id=department_id,
                  priority=priority, deadline=deadline, status="draft", confidentiality_level_id=confidentiality_level_id,
                  custom_fields=custom_fields or {}, source_entity_type=source[0] if source else None,
                  source_entity_id=source[1] if source else None, created_by=ctx.uid, external_ref=external_ref)
    db.add(req)
    db.flush()
    signals.activity(db, "request", req.id, "created", f"إنشاء الطلب {req.request_number} ({rt.name_ar})", ctx.uid, request_id=req.id)
    signals.emit(db, "request.created", {"request_id": req.id, "request_number": req.request_number, "type": rt.code,
                                         "title": req.title, "department_id": department_id})
    ctx.audit("request.create", "request", req.id, new={"number": req.request_number, "type": rt.code})
    if submit:
        submit_request(db, ctx, req)
    return req


def submit_request(db, ctx: Ctx, req: Request) -> None:
    if req.status != "draft":
        raise Conflict("لا يمكن تقديم الطلب في حالته الحالية")
    req.submitted_at = utcnow()
    req.status = "submitted"
    signals.activity(db, "request", req.id, "submitted", "تقديم الطلب وبدء الإجراءات", ctx.uid, request_id=req.id)
    signals.notify(db, [req.owner_user_id], "request.submitted", f"تم تقديم الطلب {req.request_number}", req.title,
                   link=f"/requests/{req.id}", entity_type="request", entity_id=req.id, exclude=ctx.uid)
    signals.emit(db, "request.submitted", {"request_id": req.id, "request_number": req.request_number})
    wf.start(db, ctx, req)


def closure_checklist(db, req: Request) -> list[dict]:
    rt = db.get(RequestType, req.request_type_id)
    rules = {**DEFAULT_CLOSURE, **(rt.closure_rules or {})}
    from ..api.settings_api import get_setting
    items: list[dict] = []
    if rules.get("require_workflow_complete"):
        inst = db.get(WorkflowInstance, req.current_instance_id) if req.current_instance_id else None
        items.append({"key": "workflow", "label": "اكتمال جميع مراحل مسار العمل والموافقات",
                      "ok": bool(inst and inst.status == "completed")})
    if rules.get("require_tasks"):
        open_required = db.execute(select(Task.id).where(Task.request_id == req.id, Task.is_required.is_(True),
                                                         Task.status.notin_(("completed", "cancelled")))).all()
        items.append({"key": "tasks", "label": "اكتمال جميع المهام الإلزامية", "ok": not open_required,
                      "detail": f"{len(open_required)} مهمة مفتوحة" if open_required else None})
    letter = db.execute(select(Letter).where(Letter.request_id == req.id)).scalars().first()
    if rules.get("require_letter_issued"):
        items.append({"key": "issued", "label": "إصدار الخطاب رسميًا",
                      "ok": bool(letter and letter.status in ("issued", "dispatched", "delivered", "archived"))})
    if rules.get("require_dispatch"):
        ok = bool(letter and db.execute(select(DispatchRecord.id).where(DispatchRecord.letter_id == letter.id,
                                                                        DispatchRecord.status.in_(("sent", "delivered")))).first())
        items.append({"key": "dispatch", "label": "تنفيذ الإرسال", "ok": ok})
    if rules.get("require_delivery_proof") and get_setting(db, "require_delivery_proof_for_closure"):
        ok = bool(letter and db.execute(select(DeliveryRecord.id).join(DispatchRecord, DispatchRecord.id == DeliveryRecord.dispatch_id)
                                        .where(DispatchRecord.letter_id == letter.id)).first())
        items.append({"key": "delivery_proof", "label": "وجود إثبات الاستلام", "ok": ok})
    if rules.get("require_archive"):
        doc_ids = [letter.document_id] if letter else []
        doc_ids += list(db.execute(select(RequestDocument.document_id).where(RequestDocument.request_id == req.id,
                                                                             RequestDocument.link_role == "main")).scalars())
        ok = bool(doc_ids) and db.execute(select(ArchiveRecord.id).where(ArchiveRecord.document_id.in_(doc_ids))).first() is not None
        items.append({"key": "archive", "label": "اكتمال الأرشفة", "ok": ok})
    for f in rules.get("required_fields", []):
        val = getattr(req, f, None) if hasattr(req, f) else (req.custom_fields or {}).get(f)
        items.append({"key": f"field:{f}", "label": f"استكمال الحقل الإلزامي: {f}", "ok": val not in (None, "")})
    return items


def close_request(db, ctx: Ctx, req: Request, note: str | None) -> RequestClosure:
    if req.status in ("closed", "cancelled", "draft"):
        raise Conflict("لا يمكن إغلاق الطلب في حالته الحالية")
    items = closure_checklist(db, req)
    missing = [i["label"] for i in items if not i["ok"]]
    if missing:
        raise Validation("لا يمكن إغلاق الطلب قبل استيفاء شروط الإغلاق", {"checklist": items, "missing": missing})
    now = utcnow()
    req.status, req.closed_at, req.closed_by = "closed", now, ctx.uid
    c = RequestClosure(request_id=req.id, closed_by=ctx.uid, checklist=items, note=note)
    db.add(c)
    signals.activity(db, "request", req.id, "closed", "إغلاق الطلب بعد استيفاء قائمة الإغلاق", ctx.uid, request_id=req.id, reason=note)
    watchers = [req.owner_user_id] + list(db.execute(select(RequestAssignee.user_id).where(RequestAssignee.request_id == req.id)).scalars())
    signals.notify(db, watchers, "request.closed", f"تم إغلاق الطلب {req.request_number}", req.title,
                   link=f"/requests/{req.id}", entity_type="request", entity_id=req.id, exclude=ctx.uid)
    signals.emit(db, "request.closed", {"request_id": req.id, "request_number": req.request_number})
    ctx.audit("request.close", "request", req.id, new={"checklist": items})
    return c


def reopen_request(db, ctx: Ctx, req: Request, reason: str, actions: str) -> Task:
    if req.status != "closed":
        raise Conflict("يمكن إعادة فتح الطلبات المغلقة فقط")
    last = db.execute(select(RequestClosure).where(RequestClosure.request_id == req.id, RequestClosure.reopened_at.is_(None))
                      .order_by(RequestClosure.closed_at.desc())).scalars().first()
    now = utcnow()
    if last:
        last.reopened_at, last.reopened_by, last.reopen_reason, last.reopen_actions = now, ctx.uid, reason, actions
    req.status, req.closed_at = "in_progress", None
    t = Task(task_number=next_number(db, "TSK"), request_id=req.id, title=f"إجراءات بعد إعادة الفتح — {req.title}"[:500],
             description=actions, status="assigned", priority=req.priority, department_id=req.department_id,
             created_by=ctx.uid, source="manual", start_at=now)
    db.add(t)
    db.flush()
    db.add(TaskAssignee(task_id=t.id, user_id=req.owner_user_id, assigned_by=ctx.uid))
    signals.activity(db, "request", req.id, "reopened", "إعادة فتح الطلب", ctx.uid, request_id=req.id, reason=reason,
                     new={"actions": actions})
    signals.notify(db, [req.owner_user_id], "task.assigned", f"أعيد فتح الطلب {req.request_number}", actions,
                   link=f"/requests/{req.id}", entity_type="request", entity_id=req.id, exclude=ctx.uid)
    ctx.audit("request.reopen", "request", req.id, reason=reason, new={"actions": actions})
    return t


def can_view_request(ctx: Ctx, req: Request) -> bool:
    if ctx.full_access or req.owner_user_id == ctx.uid or req.created_by == ctx.uid:
        return True
    db = ctx.db
    if db.execute(select(RequestAssignee.id).where(RequestAssignee.request_id == req.id, RequestAssignee.user_id == ctx.uid)).first():
        return True
    if db.execute(select(TaskAssignee.id).join(Task, Task.id == TaskAssignee.task_id).where(
            Task.request_id == req.id, TaskAssignee.user_id == ctx.uid)).first():
        return True
    if req.confidentiality_level_id:
        from ..models import ConfidentialityLevel
        lv = db.get(ConfidentialityLevel, req.confidentiality_level_id)
        if lv and lv.rank > ctx.clearance_rank:
            return False
    return ctx.can("requests.view", req.department_id) if req.department_id else ctx.units_for("requests.view") is None


def visible_requests_filter(ctx: Ctx):
    from ..models import ConfidentialityLevel
    part = select(Task.request_id).join(TaskAssignee, TaskAssignee.task_id == Task.id).where(TaskAssignee.user_id == ctx.uid)
    assigned = select(RequestAssignee.request_id).where(RequestAssignee.user_id == ctx.uid)
    conds = [Request.owner_user_id == ctx.uid, Request.created_by == ctx.uid, Request.id.in_(part), Request.id.in_(assigned)]
    units = ctx.units_for("requests.view")
    cleared = select(ConfidentialityLevel.id).where(ConfidentialityLevel.rank <= ctx.clearance_rank)
    level_ok = or_(Request.confidentiality_level_id.is_(None), Request.confidentiality_level_id.in_(cleared))
    if units is None:
        conds.append(level_ok)
    elif units:
        from sqlalchemy import and_
        conds.append(and_(Request.department_id.in_(units), level_ok))
    return or_(*conds)
