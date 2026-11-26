"""Incoming / outgoing / internal correspondence, cover letters, dispatch & delivery, public QR verification."""
from __future__ import annotations

from datetime import date, datetime, timedelta

from fastapi import APIRouter, Depends, File, Form, Request as HttpRequest, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select

from ..config import settings as cfg
from ..core import signals
from ..core.codes import code128_svg, qr_svg
from ..core.context import Ctx, get_ctx, public_ctx
from ..core.errors import AppError, Conflict, Forbidden, NotFound, Validation
from ..core.numbering import next_number
from ..core.security import rate_limiter
from ..models import (AddressedEntity, LetterRecipient, ArchiveFolder, Correspondent, CoverLetter, DeliveryRecord, DocumentCategory, DispatchRecord, Document, DocumentRelationship, DocumentType,
                      DocumentVersion, EmailOutbox, Letter, OrgUnit, Request, RequestDocument, RequestType, User,
                      WorkflowInstanceStage, utcnow)
from ..services import doc_access
from ..services import letter_routing as routing
from ..services import outgoing_code as oc
from ..services import documents as doc_svc
from ..services import requests as req_svc
from ..services import workflow as wf
from .common import Page, iso, level_brief, level_map, like, row, type_map, unit_names, user_names
from .documents import load_doc

router = APIRouter(prefix="/letters", tags=["letters"])
public_router = APIRouter(prefix="/public", tags=["public"])
dispatch_router = APIRouter(prefix="/dispatches", tags=["dispatch"])
routers = [dispatch_router]

PRIORITIES = ("low", "normal", "high", "urgent")
RECEIPT_METHODS = ("hand", "courier", "email", "post", "fax", "portal", "internal_system", "other")
SEND_METHODS = ("internal_system", "email", "hand", "courier", "post", "other")


def _type_id(db, code: str, given: str | None) -> str:
    if given:
        return given
    t = db.execute(select(DocumentType).where(DocumentType.code == code)).scalar_one_or_none()
    if not t:
        raise Validation("نوع المستند غير معرف")
    return t.id


def _unit_manager_user(db, ctx: Ctx, unit_id: str | None) -> str | None:
    users = wf._unit_manager_users(db, ctx.org, unit_id)
    return users[0] if users else None


def letter_brief(lt: Letter, doc: Document | None, levels, types, units, users) -> dict:
    return {
        "id": lt.id, "direction": lt.direction, "letter_number": lt.letter_number, "subject": lt.subject,
        "status": lt.status, "priority": lt.priority, "external_entity": lt.external_entity,
        "registered_at": iso(lt.registered_at), "issue_date": iso(lt.issue_date), "letter_date": iso(lt.letter_date),
        "deadline": iso(lt.deadline), "archive_status": lt.archive_status, "attachments_count": lt.attachments_count,
        "department": {"id": lt.department_id, "name": units.get(lt.department_id)} if lt.department_id else None,
        "responsible": {"id": lt.responsible_user_id, "name": users.get(lt.responsible_user_id)} if lt.responsible_user_id else None,
        "confidentiality": level_brief(levels.get(lt.confidentiality_level_id)),
        "document_type": (types[lt.document_type_id].name_ar if lt.document_type_id in types else None),
        "document_id": lt.document_id, "doc_code": doc.doc_code if doc else None, "request_id": lt.request_id,
        "correspondent_id": lt.correspondent_id, "addressed_entity_id": lt.addressed_entity_id, "folder_id": lt.folder_id,
    }


def _check_folder(db, folder_id: str | None, category_id: str | None) -> None:
    if folder_id and not db.get(ArchiveFolder, folder_id):
        raise Validation("المجلد غير موجود")
    if not folder_id and db.execute(select(ArchiveFolder.id)).first():
        raise Validation("اختر المجلد")
    if category_id and not db.get(DocumentCategory, category_id):
        raise Validation("التصنيف غير موجود")


def _manual_number(db, number: str | None) -> str | None:
    number = (number or "").strip()
    if not number:
        return None
    if db.execute(select(Letter.id).where(Letter.letter_number == number)).first():
        raise Conflict(f"الرقم {number} مستخدم لخطاب آخر")
    return number[:40]


@router.get("")
def list_letters(ctx: Ctx = Depends(get_ctx), page: Page = Depends(), direction: str | None = None,
                 status: str | None = None, q: str | None = None, department_id: str | None = None,
                 priority: str | None = None, date_from: date | None = None, date_to: date | None = None,
                 archive_status: str | None = None):
    db = ctx.db
    stmt = select(Letter, Document).join(Document, Document.id == Letter.document_id).where(doc_access.visible_filter(ctx))
    if direction:
        stmt = stmt.where(Letter.direction == direction)
    if status:
        stmt = stmt.where(Letter.status == status)
    if department_id:
        stmt = stmt.where(Letter.department_id == department_id)
    if priority:
        stmt = stmt.where(Letter.priority == priority)
    if archive_status:
        stmt = stmt.where(Letter.archive_status == archive_status)
    if date_from:
        stmt = stmt.where(Letter.registered_at >= date_from)
    if date_to:
        stmt = stmt.where(Letter.registered_at < date_to + timedelta(days=1))
    if q:
        p = like(q)
        conds = [Letter.letter_number.ilike(p), Letter.subject.ilike(p), Letter.external_entity.ilike(p),
                 Letter.external_ref_number.ilike(p), Document.doc_code.ilike(p), Letter.contact_name.ilike(p)]
        lat = oc.latin(q)
        if any(ch.isdigit() for ch in lat):
            conds.append(Letter.number_latin.ilike(like(lat)))
        stmt = stmt.where(or_(*conds))
    rows, total = page.apply(db, stmt.order_by(Letter.registered_at.desc()))
    levels, types = level_map(db), type_map(db)
    units = unit_names(db, [lt.department_id for lt, _ in rows])
    users = user_names(db, [lt.responsible_user_id for lt, _ in rows])
    return page.wrap([letter_brief(lt, d, levels, types, units, users) for lt, d in rows], total)


# ---------------------------------------------------------------- incoming --
@router.post("/incoming")
async def register_incoming(
    ctx: Ctx = Depends(get_ctx),
    file: UploadFile = File(...), attachments: list[UploadFile] = File(default=[]),
    subject: str = Form(...), summary: str = Form(None), subject_type: str = Form(None),
    letter_date: date = Form(None), external_entity: str = Form(...), external_ref_number: str = Form(None),
    recipient_user_ids: list[str] = Form(default=[]), cc_user_ids: list[str] = Form(default=[]), follow_up_user_id: str = Form(None),
    route_note: str = Form(None),
    external_ref_date: date = Form(None), contact_name: str = Form(None), department_id: str = Form(None),
    correspondent_id: str = Form(None), folder_id: str = Form(None), category_id: str = Form(None),
    letter_number: str = Form(None),
    responsible_user_id: str = Form(None), document_type_id: str = Form(None), confidentiality_level_id: str = Form(None),
    priority: str = Form("normal"), deadline: date = Form(None), required_action: str = Form(None),
    attachments_count: int = Form(None), pages_count: int = Form(None), receipt_method: str = Form("hand"),
    receiving_branch: str = Form(None), start_processing: bool = Form(True), requires_review: bool = Form(False),
):
    db = ctx.db
    ctx.require("letters.incoming.create")
    if not (summary or "").strip():
        raise Validation("ملخص الموضوع مطلوب — يُطبع في الغلاف ويساعد المستلم")
    if priority not in PRIORITIES or receipt_method not in RECEIPT_METHODS:
        raise Validation("قيمة الأولوية أو طريقة الاستلام غير صالحة")
    if department_id and not db.get(OrgUnit, department_id):
        raise Validation("الإدارة المستلمة غير موجودة")
    if correspondent_id and not db.get(Correspondent, correspondent_id):
        raise Validation("الشخص الموجّه إليه غير موجود")
    _check_folder(db, folder_id, category_id)
    manual_no = _manual_number(db, letter_number)
    start_processing = bool(start_processing and department_id)  # without a department it is registered and filed only
    recipients = [x for x in (recipient_user_ids or []) if x]
    responsible = responsible_user_id or follow_up_user_id or (_unit_manager_user(db, ctx, department_id) if department_id else None) \
        or (recipients[0] if recipients else None)
    if responsible and not db.get(User, responsible):
        raise Validation("الموظف المسؤول غير موجود")
    access_mgr = (_unit_manager_user(db, ctx, department_id) if department_id else None) or responsible
    data = await file.read()
    doc = doc_svc.create_document(db, ctx, title=subject, document_type_id=_type_id(db, "incoming_letter", document_type_id),
                                  confidentiality_level_id=confidentiality_level_id, department_id=department_id,
                                  source="incoming", owner_user_id=responsible or ctx.uid, access_manager_user_id=access_mgr,
                                  summary=summary, doc_date=letter_date, file=(file.filename, data),
                                  change_description="النسخة الأصلية الواردة")
    doc.folder_id, doc.category_id = folder_id or None, category_id or None
    att_ids = []
    for a in attachments or []:
        if not a.filename:
            continue
        adata = await a.read()
        ad = doc_svc.create_document(db, ctx, title=f"مرفق — {subject}"[:500], document_type_id=_type_id(db, "attachment", None),
                                     confidentiality_level_id=doc.confidentiality_level_id, department_id=department_id,
                                     source="incoming", owner_user_id=doc.owner_user_id, access_manager_user_id=access_mgr,
                                     file=(a.filename, adata))
        ad.folder_id = doc.folder_id
        db.add(DocumentRelationship(from_document_id=ad.id, to_document_id=doc.id, relation_type="attachment_of", created_by=ctx.uid))
        att_ids.append(ad.id)
    number = manual_no or next_number(db, "IN")
    lt = Letter(direction="incoming", letter_number=number, number_latin=oc.latin(number), correspondent_id=correspondent_id or None,
                folder_id=folder_id or None, document_id=doc.id, subject=subject.strip()[:500],
                summary=summary, subject_type=subject_type, letter_date=letter_date, external_entity=external_entity.strip(),
                external_ref_number=external_ref_number, external_ref_date=external_ref_date, contact_name=contact_name,
                department_id=department_id, responsible_user_id=responsible, document_type_id=doc.document_type_id,
                confidentiality_level_id=doc.confidentiality_level_id, priority=priority, deadline=deadline,
                required_action=required_action, attachments_count=attachments_count if attachments_count is not None else len(att_ids),
                pages_count=pages_count or doc.page_count, receipt_method=receipt_method, receiving_branch=receiving_branch,
                received_by_user_id=ctx.uid, status="registered", created_by=ctx.uid)
    db.add(lt)
    db.flush()
    # the letter goes to the people it is addressed to (their own incoming box) — not to everybody
    routing.route(db, ctx, lt, recipients, role="to", note=route_note)
    routing.route(db, ctx, lt, [x for x in (cc_user_ids or []) if x and x not in recipients], role="cc", note=route_note)
    if follow_up_user_id and follow_up_user_id not in recipients:
        routing.route(db, ctx, lt, [follow_up_user_id], role="follow_up", note=route_note)
    doc_svc.generate_cover(db, ctx, doc, lt)
    if start_processing:
        req = req_svc.create_request(db, ctx, type_code="incoming_letter", title=f"معالجة الوارد {lt.letter_number}: {subject}"[:500],
                                     description=required_action, owner_user_id=responsible or ctx.uid, department_id=department_id,
                                     priority=priority, deadline=datetime.combine(deadline, datetime.min.time()) if deadline else None,
                                     confidentiality_level_id=doc.confidentiality_level_id,
                                     custom_fields={"requires_review": requires_review}, source=("letter", lt.id))
        lt.request_id = req.id
        db.add(RequestDocument(request_id=req.id, document_id=doc.id, link_role="main", linked_by=ctx.uid))
        for aid in att_ids:
            db.add(RequestDocument(request_id=req.id, document_id=aid, link_role="attachment", linked_by=ctx.uid))
        db.flush()
        req_svc.submit_request(db, ctx, req)
    signals.activity(db, "letter", lt.id, "registered", f"تسجيل وارد برقم {lt.letter_number} من {lt.external_entity}", ctx.uid,
                     request_id=lt.request_id)
    signals.notify(db, [responsible, access_mgr], "letter.incoming", f"وارد جديد {lt.letter_number}: {subject}",
                   f"من: {external_entity}", link=f"/letters/{lt.id}", entity_type="letter", entity_id=lt.id,
                   priority="high" if priority in ("high", "urgent") else "normal", exclude=ctx.uid)
    signals.emit(db, "letter.registered", {"letter_id": lt.id, "letter_number": lt.letter_number, "direction": "incoming",
                                           "document_id": doc.id, "request_id": lt.request_id})
    ctx.audit("letter.incoming.register", "letter", lt.id, new={"number": lt.letter_number, "doc": doc.doc_code})
    ctx.commit()
    return {"id": lt.id, "letter_number": lt.letter_number, "document_id": doc.id, "doc_code": doc.doc_code, "request_id": lt.request_id}


# ---------------------------------------------------------------- outgoing --
@router.post("/outgoing")
async def create_outgoing(
    ctx: Ctx = Depends(get_ctx),
    file: UploadFile | None = File(None), subject: str = Form(...), summary: str = Form(None),
    recipient_type: str = Form("external"), external_entity: str = Form(None), contact_name: str = Form(None),
    recipient_unit_id: str = Form(None), department_id: str = Form(None), document_type_id: str = Form(None),
    confidentiality_level_id: str = Form(None), priority: str = Form("normal"), deadline: date = Form(None),
    sending_method: str = Form("hand"), related_incoming_id: str = Form(None), requires_executive: bool = Form(False),
    direction: str = Form("outgoing"), correspondent_id: str = Form(None), addressed_entity_id: str = Form(None),
    folder_id: str = Form(None), category_id: str = Form(None), letter_date: date = Form(None),
    letter_number: str = Form(None), register_now: bool = Form(False),
):
    db = ctx.db
    if not (ctx.can_any_scope("letters.outgoing.create") or ctx.can_any_scope("letters.prepare_draft")):
        ctx.require("letters.outgoing.create")
    if not (summary or "").strip():
        raise Validation("ملخص الموضوع مطلوب — يُطبع في الغلاف")
    if direction not in ("outgoing", "internal") or recipient_type not in ("external", "internal"):
        raise Validation("نوع الخطاب غير صالح")
    if priority not in PRIORITIES or sending_method not in SEND_METHODS:
        raise Validation("قيمة الأولوية أو طريقة الإرسال غير صالحة")
    if direction == "internal" and not recipient_unit_id:
        raise Validation("حدد الإدارة المستلمة للخطاب الداخلي")
    corr = db.get(Correspondent, correspondent_id) if correspondent_id else None
    ent = db.get(AddressedEntity, addressed_entity_id) if addressed_entity_id else None
    if direction == "outgoing":
        if not corr or not ent:
            raise Validation("اختر المُصدِر (رمز الصادر) والجهة المُخاطَبة — منهما يتولّد رقم الصادر")
        external_entity = external_entity or ent.name
        contact_name = contact_name or ent.delegate_name or ent.senior_name
    _check_folder(db, folder_id, category_id)
    manual_no = _manual_number(db, letter_number) if register_now else None
    if register_now:
        # only the Super Admin, who is the Executive Director, issues an outgoing letter without a request
        if not ctx.full_access:
            raise Forbidden("إرسال الخطاب الصادر مباشرة متاح للمدير التنفيذي فقط — سيُرسل خطابك له للموافقة على الإرسال")
        if file is None or not file.filename:
            raise Validation("ارفع ملف الخطاب الموقّع")
    department_id = department_id or (ctx.employee.primary_org_unit_id if ctx.employee else None)
    if related_incoming_id:
        rel = db.get(Letter, related_incoming_id)
        if not rel or rel.direction != "incoming" or not doc_access.evaluate(ctx, db.get(Document, rel.document_id), "view_metadata").allowed:
            raise Validation("الخطاب الوارد المرتبط غير موجود")
    payload = (file.filename, await file.read()) if file is not None and file.filename else None
    code = "outgoing_letter" if direction == "outgoing" else "internal_letter"
    doc = doc_svc.create_document(db, ctx, title=subject, document_type_id=_type_id(db, code, document_type_id),
                                  confidentiality_level_id=confidentiality_level_id, department_id=department_id,
                                  source="outgoing" if direction == "outgoing" else "internal", owner_user_id=ctx.uid,
                                  access_manager_user_id=_unit_manager_user(db, ctx, department_id) or ctx.uid,
                                  summary=summary, doc_date=letter_date, file=payload,
                                  change_description="الخطاب الموقّع" if register_now else "المسودة الأولى",
                                  status="registered" if register_now else "draft")
    doc.folder_id, doc.category_id = folder_id or None, category_id or None
    lt = Letter(direction=direction, document_id=doc.id, correspondent_id=corr.id if corr else None,
                addressed_entity_id=ent.id if ent else None, folder_id=folder_id or None, letter_date=letter_date, subject=subject.strip()[:500], summary=summary,
                external_entity=external_entity, contact_name=contact_name, recipient_type=recipient_type if direction == "outgoing" else "internal",
                recipient_unit_id=recipient_unit_id, department_id=department_id, responsible_user_id=ctx.uid,
                prepared_by=ctx.uid, document_type_id=doc.document_type_id, confidentiality_level_id=doc.confidentiality_level_id,
                priority=priority, deadline=deadline, sending_method=sending_method if direction == "outgoing" else "internal_system",
                related_incoming_id=related_incoming_id, status="draft", created_by=ctx.uid)
    db.add(lt)
    db.flush()
    if related_incoming_id:
        rel = db.get(Letter, related_incoming_id)
        db.add(DocumentRelationship(from_document_id=doc.id, to_document_id=rel.document_id, relation_type="reply_to", created_by=ctx.uid))
    if register_now:
        _assign_number(db, lt, manual_no)
        lt.issue_date, lt.issued_by, lt.status = utcnow(), ctx.uid, "issued"
        _rerender_with_code(db, ctx, lt, doc)  # the code is stamped inside the letter, never on the cover
        v = db.get(DocumentVersion, doc.current_version_id)
        v.is_official, v.is_draft, v.approval_status = True, False, "approved"
        doc.official_version_id, doc.status, doc.is_locked = v.id, "official", True
        doc_svc.generate_cover(db, ctx, doc, lt)
        signals.activity(db, "letter", lt.id, "issued", f"تسجيل صادر برقم {lt.letter_number}", ctx.uid)
        signals.emit(db, "letter.issued", {"letter_id": lt.id, "letter_number": lt.letter_number, "document_id": doc.id})
        ctx.audit(f"letter.{direction}.register", "letter", lt.id, new={"number": lt.letter_number, "doc": doc.doc_code})
        ctx.commit()
        return {"id": lt.id, "document_id": doc.id, "doc_code": doc.doc_code, "letter_number": lt.letter_number,
                "request_id": None, "request_number": None}
    req = req_svc.create_request(db, ctx, type_code="outgoing_letter",
                                 title=("خطاب صادر: " if direction == "outgoing" else "خطاب داخلي: ") + subject,
                                 description=summary, department_id=department_id, priority=priority,
                                 deadline=datetime.combine(deadline, datetime.min.time()) if deadline else None,
                                 confidentiality_level_id=doc.confidentiality_level_id,
                                 custom_fields={"requires_executive": requires_executive}, source=("letter", lt.id))
    lt.request_id = req.id
    db.add(RequestDocument(request_id=req.id, document_id=doc.id, link_role="main", linked_by=ctx.uid))
    db.flush()
    req_svc.submit_request(db, ctx, req)
    if payload:
        _skip_prepared_draft(db, ctx, req)  # the letter is ready: it goes straight to the Executive Director
    signals.activity(db, "letter", lt.id, "draft_created", "إنشاء مسودة خطاب", ctx.uid, request_id=req.id)
    signals.emit(db, "letter.draft_created", {"letter_id": lt.id, "direction": direction, "request_id": req.id})
    ctx.audit(f"letter.{direction}.create", "letter", lt.id, new={"doc": doc.doc_code, "request": req.request_number})
    ctx.commit()
    return {"id": lt.id, "document_id": doc.id, "doc_code": doc.doc_code, "request_id": req.id, "request_number": req.request_number}


@router.get("/approvals")
def outgoing_approvals(ctx: Ctx = Depends(get_ctx), status: str = "pending", size: int = 100):
    """The Executive Director's own box: outgoing letters waiting for his decision to send (or already decided)."""
    from ..models import Approval, TaskAssignee, Task
    db = ctx.db
    q = (select(WorkflowInstanceStage, Letter, Request).join(Letter, Letter.request_id == WorkflowInstanceStage.request_id)
         .join(Request, Request.id == Letter.request_id)
         .where(WorkflowInstanceStage.kind == "executive_approval", Letter.direction == "outgoing"))
    if status == "pending":
        q = q.where(WorkflowInstanceStage.status == "active")
        if not ctx.full_access:
            mine = select(Task.stage_instance_id).join(TaskAssignee, TaskAssignee.task_id == Task.id).where(
                TaskAssignee.user_id == ctx.uid, TaskAssignee.is_active.is_(True))
            q = q.where(WorkflowInstanceStage.id.in_(mine))
    else:
        q = q.where(WorkflowInstanceStage.status.in_(("completed", "returned", "rejected")))
        if not ctx.full_access:
            q = q.where(WorkflowInstanceStage.id.in_(select(Approval.stage_instance_id).where(Approval.actor_id == ctx.uid)))
    rows = db.execute(q.order_by(WorkflowInstanceStage.started_at.desc()).limit(min(size, 300))).all()
    users = user_names(db, [r.owner_user_id for _, _, r in rows])
    units = unit_names(db, [lt.department_id for _, lt, _ in rows])
    corr = {c.id: c for c in db.execute(select(Correspondent)).scalars()}
    ents = {e.id: e for e in db.execute(select(AddressedEntity)).scalars()}
    decided = {}
    if status != "pending" and rows:
        for a in db.execute(select(Approval).where(Approval.stage_instance_id.in_([st.id for st, _, _ in rows])).order_by(Approval.created_at)).scalars():
            decided[a.stage_instance_id] = a
    items = []
    for st, lt, req in rows:
        c, e = corr.get(lt.correspondent_id), ents.get(lt.addressed_entity_id)
        expected = oc.preview(db, c, e) if (c and e and not lt.letter_number) else None
        d = decided.get(st.id)
        items.append({
            "letter_id": lt.id, "document_id": lt.document_id, "request_id": req.id, "request_number": req.request_number,
            "stage_id": st.id, "stage_status": st.status, "subject": lt.subject, "summary": lt.summary,
            "entity": f"{e.code} — {e.name}" if e else lt.external_entity, "issuer": f"{c.code} — {c.name}" if c else None,
            "requested_by": users.get(req.owner_user_id), "department": units.get(lt.department_id),
            "submitted_at": iso(st.started_at), "due_at": iso(st.due_at), "letter_number": lt.letter_number, "expected_number": expected,
            "letter_status": lt.status, "priority": lt.priority,
            "decision": d.decision if d else None, "decision_comment": d.comment if d else None, "decided_at": iso(d.created_at) if d else None,
        })
    return {"items": items, "count": len(items)}


@router.get("/inbox/mine")
def my_letters(ctx: Ctx = Depends(get_ctx), page: Page = Depends(), status: str | None = None):
    """Letters addressed or forwarded to me — each person's own incoming box."""
    db = ctx.db
    stmt = (select(LetterRecipient, Letter, Document).join(Letter, Letter.id == LetterRecipient.letter_id)
            .join(Document, Document.id == Letter.document_id).where(LetterRecipient.user_id == ctx.uid))
    if status == "open":
        stmt = stmt.where(LetterRecipient.status == "active")
    elif status:
        stmt = stmt.where(LetterRecipient.status == status)
    rows, total = page.apply(db, stmt.order_by(LetterRecipient.routed_at.desc()))
    levels, types = level_map(db), type_map(db)
    units = unit_names(db, [lt.department_id for _, lt, _ in rows])
    users = user_names(db, [r.routed_by for r, _, _ in rows] + [lt.responsible_user_id for _, lt, _ in rows])
    items = []
    for r, lt, d in rows:
        b = letter_brief(lt, d, levels, types, units, users)
        b.update({"recipient_id": r.id, "route_role": routing.ROLES.get(r.role, r.role), "route_status": r.status,
                  "routed_by": users.get(r.routed_by), "routed_at": iso(r.routed_at), "read_at": iso(r.read_at), "note": r.note})
        items.append(b)
    unread = db.execute(select(func.count()).select_from(LetterRecipient).where(
        LetterRecipient.user_id == ctx.uid, LetterRecipient.status == "active", LetterRecipient.read_at.is_(None))).scalar() or 0
    out = page.wrap(items, total)
    out["unread"] = unread
    return out


class ForwardIn(BaseModel):
    user_ids: list[str] = Field(min_length=1, max_length=50)
    role: str = Field(default="to", pattern="^(to|cc|follow_up)$")
    note: str | None = Field(default=None, max_length=1000)


@router.post("/{lid}/forward")
def forward_letter(lid: str, body: ForwardIn, ctx: Ctx = Depends(get_ctx)):
    lt, _doc = _load_letter(ctx, lid)
    rows = routing.forward(ctx.db, ctx, lt, body.user_ids, body.note, body.role)
    ctx.commit()
    return {"ok": True, "routed": len(rows)}


@router.post("/{lid}/read")
def mark_letter_read(lid: str, ctx: Ctx = Depends(get_ctx)):
    r = routing.active_row(ctx.db, lid, ctx.uid)
    if r and not r.read_at:
        r.read_at = utcnow()
        ctx.commit()
    return {"ok": True}


@router.post("/{lid}/done")
def mark_letter_done(lid: str, ctx: Ctx = Depends(get_ctx)):
    lt, _doc = _load_letter(ctx, lid)
    r = routing.active_row(ctx.db, lid, ctx.uid)
    if not r:
        raise NotFound("الخطاب ليس في صندوقك")
    r.status, r.closed_at = "done", utcnow()
    r.read_at = r.read_at or utcnow()
    signals.activity(ctx.db, "letter", lt.id, "recipient_done", f"أنهى {ctx.user.display_name} ما يخصه من الخطاب", ctx.uid,
                     request_id=lt.request_id)
    ctx.audit("letter.recipient_done", "letter", lt.id)
    ctx.commit()
    return {"ok": True}


def _assign_number(db, lt: Letter, manual: str | None = None) -> None:
    """Outgoing: issuer code+sequence - entity code - date. Internal letters keep the INT sequence."""
    if manual:
        lt.letter_number = manual
    elif lt.direction == "outgoing" and lt.correspondent_id and lt.addressed_entity_id:
        on = lt.letter_date or date.today()
        lt.letter_number = oc.allocate(db, db.get(Correspondent, lt.correspondent_id), db.get(AddressedEntity, lt.addressed_entity_id), on)
    else:
        lt.letter_number = next_number(db, "OUT" if lt.direction == "outgoing" else "INT")
    lt.number_latin = oc.latin(lt.letter_number)


def _load_letter(ctx: Ctx, lid: str, action: str = "view_metadata") -> tuple[Letter, Document]:
    lt = ctx.db.get(Letter, lid)
    if not lt:
        raise NotFound()
    doc = load_doc(ctx, lt.document_id, action)
    return lt, doc


@router.get("/{lid}")
def get_letter(lid: str, ctx: Ctx = Depends(get_ctx)):
    db = ctx.db
    lt, doc = _load_letter(ctx, lid)
    levels, types = level_map(db), type_map(db)
    disp = list(db.execute(select(DispatchRecord).where(DispatchRecord.letter_id == lt.id).order_by(DispatchRecord.attempt_no)).scalars())
    deliveries = {d.dispatch_id: d for d in db.execute(select(DeliveryRecord).where(DeliveryRecord.dispatch_id.in_([x.id for x in disp]))).scalars()} if disp else {}
    ids = [lt.responsible_user_id, lt.prepared_by, lt.reviewed_by, lt.approved_by, lt.issued_by, lt.created_by, lt.received_by_user_id]
    ids += [x.sent_by for x in disp] + [x.prepared_by for x in disp]
    users = user_names(db, ids)
    units = unit_names(db, [lt.department_id, lt.recipient_unit_id])
    out = letter_brief(lt, doc, levels, types, units, users)
    req = db.get(Request, lt.request_id) if lt.request_id else None
    related = db.get(Letter, lt.related_incoming_id) if lt.related_incoming_id else None
    replies = db.execute(select(Letter).where(Letter.related_incoming_id == lt.id)).scalars().all()
    atts = db.execute(select(Document).join(DocumentRelationship, DocumentRelationship.from_document_id == Document.id).where(
        DocumentRelationship.to_document_id == doc.id, DocumentRelationship.relation_type == "attachment_of")).scalars().all()
    active_stage = None
    if req and req.current_instance_id:
        st = db.execute(select(WorkflowInstanceStage).where(WorkflowInstanceStage.instance_id == req.current_instance_id,
                                                            WorkflowInstanceStage.status == "active")).scalars().first()
        if st:
            active_stage = {"id": st.id, "kind": st.kind, "name_ar": st.name_ar}
    out.update({
        "summary": lt.summary, "subject_type": lt.subject_type, "external_ref_number": lt.external_ref_number,
        "external_ref_date": iso(lt.external_ref_date), "contact_name": lt.contact_name, "recipient_type": lt.recipient_type,
        "recipient_unit": {"id": lt.recipient_unit_id, "name": units.get(lt.recipient_unit_id)} if lt.recipient_unit_id else None,
        "required_action": lt.required_action, "pages_count": lt.pages_count, "receipt_method": lt.receipt_method,
        "receiving_branch": lt.receiving_branch, "sending_method": lt.sending_method,
        "people": {k: users.get(getattr(lt, k)) for k in ("prepared_by", "reviewed_by", "approved_by", "issued_by", "created_by", "received_by_user_id")},
        "request": {"id": req.id, "request_number": req.request_number, "status": req.status} if req and req_svc.can_view_request(ctx, req) else None,
        "related_incoming": {"id": related.id, "letter_number": related.letter_number, "subject": related.subject} if related else None,
        "replies": [{"id": r.id, "letter_number": r.letter_number, "subject": r.subject, "status": r.status} for r in replies],
        "attachments": [{"id": a.id, "doc_code": a.doc_code, "title": a.title} for a in atts],
        "dispatches": [{**row(x), "sent_by_name": users.get(x.sent_by),
                        "delivery": row(deliveries[x.id]) if x.id in deliveries else None} for x in disp],
        "document_permissions": doc_access.allowed_actions(ctx, doc, levels),
        "can": {
            "issue": lt.direction in ("outgoing", "internal") and lt.status in ("approved", "under_review", "draft", "returned")
                     and ctx.can_any_scope("letters.issue"),
            "dispatch": lt.status in ("issued", "dispatched") and ctx.can_any_scope("letters.dispatch"),
            "cover": ctx.can_any_scope("letters.cover.generate"),
        },
        "active_stage": active_stage,
    })
    corr = db.get(Correspondent, lt.correspondent_id) if lt.correspondent_id else None
    ent = db.get(AddressedEntity, lt.addressed_entity_id) if lt.addressed_entity_id else None
    fol = db.get(ArchiveFolder, lt.folder_id or doc.folder_id) if (lt.folder_id or doc.folder_id) else None
    cat = db.get(DocumentCategory, doc.category_id) if doc.category_id else None
    mine = routing.active_row(db, lt.id, ctx.uid)
    out.update({
        "recipients": routing.history(db, lt.id),
        "my_recipient": {"id": mine.id, "role": mine.role, "read_at": iso(mine.read_at)} if mine else None,
        "can_forward": routing.can_route(ctx, lt),
        "correspondent": {"id": corr.id, "code": corr.code, "name": corr.name, "title": corr.title} if corr else None,
        "addressed_entity": {"id": ent.id, "code": ent.code, "name": ent.name, "category": ent.category} if ent else None,
        "folder": {"id": fol.id, "name": fol.name} if fol else None,
        "category": {"id": cat.id, "name": cat.name_ar} if cat else None,
    })
    return out


class LetterUpdate(BaseModel):
    subject: str | None = Field(default=None, max_length=500)
    summary: str | None = None
    subject_type: str | None = None
    external_entity: str | None = None
    external_ref_number: str | None = None
    contact_name: str | None = None
    priority: str | None = Field(default=None, pattern="^(low|normal|high|urgent)$")
    deadline: date | None = None
    required_action: str | None = None
    attachments_count: int | None = None
    pages_count: int | None = None
    receiving_branch: str | None = None
    responsible_user_id: str | None = None
    reason: str | None = None


@router.patch("/{lid}")
def update_letter(lid: str, body: LetterUpdate, ctx: Ctx = Depends(get_ctx)):
    lt, doc = _load_letter(ctx, lid, "edit_metadata")
    if lt.letter_number and lt.direction != "incoming" and lt.status in ("issued", "dispatched", "delivered", "archived"):
        raise Conflict("لا يمكن تعديل بيانات خطاب صادر بعد إصداره رسميًا")
    data = body.model_dump(exclude_unset=True)
    reason = data.pop("reason", None)
    old = {k: iso(getattr(lt, k)) for k in data}
    for k, v in data.items():
        setattr(lt, k, v)
    if "subject" in data:
        doc.title = data["subject"]
    signals.activity(ctx.db, "letter", lt.id, "updated", "تعديل بيانات الخطاب", ctx.uid, request_id=lt.request_id, old=old,
                     new={k: iso(v) for k, v in data.items()}, reason=reason)
    ctx.audit("letter.update", "letter", lt.id, old=old, new={k: iso(v) for k, v in data.items()}, reason=reason)
    ctx.commit()
    return {"ok": True}


def _skip_prepared_draft(db, ctx: Ctx, req: Request) -> None:
    st = db.execute(select(WorkflowInstanceStage).where(WorkflowInstanceStage.request_id == req.id, WorkflowInstanceStage.status == "active",
                                                        WorkflowInstanceStage.kind == "task")).scalars().first()
    if st:
        wf.act(db, ctx, st.id, "completed", "الخطاب جاهز ومرفق عند الإنشاء", system=True)


def _stamp_code(db, ctx: Ctx, lt: Letter, doc: Document) -> None:
    """An uploaded outgoing letter gets its code stamped at the top of its first page — the code lives inside the letter."""
    import pymupdf
    from ..core import files as fstore
    from ..services.letter_templates import BASE_CSS, _date_ar, _e, _fonts
    v = db.get(DocumentVersion, doc.current_version_id) if doc.current_version_id else None
    sf = db.get(fstore.StoredFile, v.file_id) if v else None
    if not sf or sf.mime != "application/pdf" or not lt.letter_number:
        return
    try:
        pdf = pymupdf.open(stream=fstore.read(sf), filetype="pdf")
        page = pdf[0]
        r = page.rect
        box = pymupdf.Rect(r.x0 + 28, r.y0 + 22, r.x0 + 250, r.y0 + 78)
        page.draw_rect(box, color=(0.06, 0.42, 0.38), fill=(1, 1, 1), width=1.2, fill_opacity=0.92)
        arch, font_css = _fonts()
        on = lt.letter_date or utcnow().date()
        page.insert_htmlbox(box + (6, 4, -6, -2), f'<div style="font-size:10.5pt; line-height:1.5"><b>صادر:</b> {_e(lt.letter_number)}<br>'
                            f'<b>التاريخ:</b> {_date_ar(on)}</div>', css=BASE_CSS + font_css, archive=arch)
        data = pdf.tobytes(garbage=3, deflate=True)
        pdf.close()
    except Exception:
        return
    doc_svc.add_version(db, ctx, doc, f"{lt.letter_number}.pdf", data, "الخطاب مختومًا برقم الصادر", is_draft=False)


def _rerender_with_code(db, ctx: Ctx, lt: Letter, doc: Document) -> None:
    """The code goes inside the letter: a template letter is re-rendered with it, an uploaded PDF is stamped with it."""
    tpl = (doc.metadata_fields or {}).get("template")
    if not lt.letter_number:
        return
    if not tpl:
        if lt.direction == "outgoing":
            _stamp_code(db, ctx, lt, doc)
        return
    from ..services import letter_templates as lt_tpl
    ent = db.get(AddressedEntity, lt.addressed_entity_id) if lt.addressed_entity_id else None
    pdf = lt_tpl.render(db, tpl["key"], tpl.get("fields") or {}, on=lt.letter_date or utcnow().date(), code=lt.letter_number,
                        entity_name=ent.name if ent else lt.external_entity)
    doc_svc.add_version(db, ctx, doc, f"{lt.letter_number}.pdf", pdf, "النسخة الصادرة برقم الصادر", is_draft=False)


def _issue(db, ctx: Ctx, lt: Letter, doc: Document, req: Request | None, note: str = "إصدار رسمي") -> None:
    _assign_number(db, lt)
    lt.issue_date, lt.issued_by, lt.status = utcnow(), ctx.uid, "issued"
    _rerender_with_code(db, ctx, lt, doc)
    v = db.get(DocumentVersion, doc.current_version_id)
    v.is_official, v.is_draft = True, False
    if v.approval_status == "none":
        v.approval_status = "approved"
    doc.official_version_id, doc.status, doc.is_locked = v.id, "official", True
    doc_svc.generate_cover(db, ctx, doc, lt)
    signals.activity(db, "letter", lt.id, "issued", f"{note} برقم {lt.letter_number} (النسخة {v.version_no} معتمدة ومثبتة)",
                     ctx.uid, request_id=lt.request_id)
    signals.notify(db, [lt.prepared_by, doc.owner_user_id, lt.created_by], "letter.issued", f"تم إصدار الخطاب {lt.letter_number}", lt.subject,
                   link=f"/letters/{lt.id}", entity_type="letter", entity_id=lt.id, exclude=ctx.uid)
    signals.emit(db, "letter.issued", {"letter_id": lt.id, "letter_number": lt.letter_number, "document_id": doc.id})
    ctx.audit("letter.issue", "letter", lt.id, new={"number": lt.letter_number, "official_version": v.version_no})
    if req:
        wf.complete_system_stage(db, ctx, req, "issuance", f"الإصدار الرسمي برقم {lt.letter_number}")


def auto_issue_after_approval(db, ctx: Ctx, req: Request) -> None:
    """When the Executive Director approves sending, the letter is issued and numbered at once (no extra step)."""
    lt = db.execute(select(Letter).where(Letter.request_id == req.id)).scalars().first()
    if not lt or lt.direction != "outgoing" or lt.letter_number or not (lt.correspondent_id and lt.addressed_entity_id):
        return
    active = db.execute(select(WorkflowInstanceStage).where(WorkflowInstanceStage.request_id == req.id, WorkflowInstanceStage.status == "active",
                                                            WorkflowInstanceStage.kind == "issuance")).scalars().first()
    doc = db.get(Document, lt.document_id)
    if active and doc and doc.current_version_id:
        _issue(db, ctx, lt, doc, req, "موافقة المدير التنفيذي وإصدار الخطاب")


class GenerateIn(BaseModel):
    template_key: str = Field(pattern="^(external_letter|internal_decision|report)$")
    title: str = Field(min_length=2, max_length=500)
    folder_id: str | None = None
    category_id: str | None = None
    doc_date: date | None = None
    summary: str | None = None
    confidentiality_level_id: str | None = None
    # external letter
    correspondent_id: str | None = None
    addressed_entity_id: str | None = None
    recipient_name: str | None = None
    recipient_title: str | None = None
    greeting_reason: str | None = None
    reference_text: str | None = None
    cooperation_context: str | None = None
    request_body: str | None = None
    sender_name: str | None = None
    sender_title: str | None = None
    # internal decision
    decision_no: str | None = None
    decision_year: str | None = None
    extra_legal_basis: list[str] = []
    article1_text: str | None = None
    article2_text: str | None = None
    signer_person: str | None = None
    signer_name: str | None = None
    signer_title: str | None = None
    # report
    report_kind: str = Field(default="internal", pattern="^(internal|external)$")
    section1_text: str | None = None
    section2_text: str | None = None
    section3_points: list[str] = []


@router.post("/generate")
def generate_from_template(body: GenerateIn, ctx: Ctx = Depends(get_ctx)):
    """«إنشاء مستند من قالب»: the document is generated on the alliance letterhead and filed.
    External letters follow the outgoing rule: the Executive Director (Super Admin) issues at once; others request his approval."""
    from ..services import letter_templates as lt_tpl
    db = ctx.db
    k = body.template_key
    _check_folder(db, body.folder_id, body.category_id)
    on = body.doc_date or utcnow().date()
    data = body.model_dump()
    tpl_fields = {x: data[x] for x in data if x not in ("template_key", "folder_id", "category_id", "doc_date", "confidentiality_level_id", "summary")}
    if k == "external_letter":
        if not (ctx.can_any_scope("letters.outgoing.create") or ctx.can_any_scope("letters.prepare_draft")):
            ctx.require("letters.outgoing.create")
        corr = db.get(Correspondent, body.correspondent_id) if body.correspondent_id else None
        ent = db.get(AddressedEntity, body.addressed_entity_id) if body.addressed_entity_id else None
        if not corr or not ent:
            raise Validation("اختر المُصدِر (رمز الصادر) والجهة المُخاطَبة")
        if not (body.request_body or "").strip():
            raise Validation("اكتب «نرجو التكرم بـ...» — مضمون الطلب الأساسي في الخطاب")
        tpl_fields["sender_name"] = body.sender_name or corr.name
        tpl_fields["sender_title"] = body.sender_title or corr.title
        direct = ctx.full_access
        number = oc.allocate(db, corr, ent, on) if direct else None
        pdf = lt_tpl.render(db, k, tpl_fields, on=on, code=number, entity_name=ent.name)
        department_id = ctx.employee.primary_org_unit_id if ctx.employee else None
        summary = (body.summary or body.request_body or "").strip()[:2000]
        doc = doc_svc.create_document(db, ctx, title=body.title, document_type_id=_type_id(db, "outgoing_letter", None),
                                      confidentiality_level_id=body.confidentiality_level_id, department_id=department_id, source="outgoing",
                                      owner_user_id=ctx.uid, access_manager_user_id=_unit_manager_user(db, ctx, department_id) or ctx.uid,
                                      summary=summary, doc_date=on, file=(f"{number or 'draft'}.pdf", pdf),
                                      metadata={"template": {"key": k, "fields": tpl_fields}},
                                      change_description="مولَّد من قالب «خطاب خارجي»", status="registered" if direct else "draft")
        doc.folder_id, doc.category_id = body.folder_id or None, body.category_id or None
        lt = Letter(direction="outgoing", document_id=doc.id, subject=body.title.strip()[:500], summary=summary, letter_date=on,
                    external_entity=ent.name, contact_name=body.recipient_name or ent.delegate_name or ent.senior_name, recipient_type="external",
                    correspondent_id=corr.id, addressed_entity_id=ent.id, folder_id=body.folder_id or None, department_id=department_id,
                    responsible_user_id=ctx.uid, prepared_by=ctx.uid, document_type_id=doc.document_type_id,
                    confidentiality_level_id=doc.confidentiality_level_id, sending_method="hand", status="draft", created_by=ctx.uid)
        db.add(lt)
        db.flush()
        if direct:
            lt.letter_number, lt.number_latin = number, oc.latin(number)
            lt.issue_date, lt.issued_by, lt.status = utcnow(), ctx.uid, "issued"
            v = db.get(DocumentVersion, doc.current_version_id)
            v.is_official, v.is_draft, v.approval_status = True, False, "approved"
            doc.official_version_id, doc.status, doc.is_locked = v.id, "official", True
            doc_svc.generate_cover(db, ctx, doc, lt)
            signals.activity(db, "letter", lt.id, "issued", f"إصدار خطاب خارجي من القالب برقم {number}", ctx.uid)
            signals.emit(db, "letter.issued", {"letter_id": lt.id, "letter_number": number, "document_id": doc.id})
            ctx.audit("letter.generate", "letter", lt.id, new={"template": k, "number": number, "doc": doc.doc_code})
            ctx.commit()
            return {"kind": "letter", "id": lt.id, "document_id": doc.id, "letter_number": number}
        req = req_svc.create_request(db, ctx, type_code="outgoing_letter", title="خطاب صادر: " + body.title, description=summary,
                                     department_id=department_id, priority="normal", confidentiality_level_id=doc.confidentiality_level_id,
                                     custom_fields={}, source=("letter", lt.id))
        lt.request_id = req.id
        db.add(RequestDocument(request_id=req.id, document_id=doc.id, link_role="main", linked_by=ctx.uid))
        db.flush()
        req_svc.submit_request(db, ctx, req)
        _skip_prepared_draft(db, ctx, req)
        signals.activity(db, "letter", lt.id, "draft_created", "خطاب خارجي من القالب — أُرسل للمدير التنفيذي للموافقة على الإرسال", ctx.uid, request_id=req.id)
        ctx.audit("letter.generate", "letter", lt.id, new={"template": k, "doc": doc.doc_code, "request": req.request_number})
        ctx.commit()
        return {"kind": "request", "id": lt.id, "document_id": doc.id, "request_id": req.id, "request_number": req.request_number}

    # internal decision / report: generated and filed in the archive (as the previous system did); anyone may prepare one,
    # it becomes official only with the Executive Director's approval (unless he prepared it himself)
    if not (ctx.full_access or ctx.can_any_scope("archive.upload") or ctx.can_any_scope("requests.create")):
        ctx.require("archive.upload")
    if k == "internal_decision" and not ((body.decision_no or "").strip() and (body.article1_text or "").strip()):
        raise Validation("رقم القرار والمادة الأولى مطلوبان")
    if k == "report" and not ((body.section1_text or "").strip() and (body.section2_text or "").strip()):
        raise Validation("«أولاً: عام» و«ثانياً: التفصيلات» مطلوبان")
    if k == "internal_decision" and body.signer_person:
        c = db.get(Correspondent, body.signer_person)
        if c:
            tpl_fields["signer_name"] = body.signer_name or c.name
            tpl_fields["signer_title"] = body.signer_title or c.title
    if k == "internal_decision" and not body.decision_year:
        tpl_fields["decision_year"] = str(on.year)
    pdf = lt_tpl.render(db, k, tpl_fields, on=on)
    department_id = ctx.employee.primary_org_unit_id if ctx.employee else None
    summary = (body.summary or (body.article1_text if k == "internal_decision" else body.section1_text) or "").strip()[:2000]
    doc = doc_svc.create_document(db, ctx, title=body.title, document_type_id=_type_id(db, lt_tpl.TEMPLATES[k]["doc_type"], None),
                                  confidentiality_level_id=body.confidentiality_level_id, department_id=department_id,
                                  source="internal" if k == "internal_decision" else "general", owner_user_id=ctx.uid,
                                  access_manager_user_id=_unit_manager_user(db, ctx, department_id) or ctx.uid, summary=summary, doc_date=on,
                                  file=(f"{k}.pdf", pdf), metadata={"template": {"key": k, "fields": tpl_fields}},
                                  change_description=f"مولَّد من قالب «{lt_tpl.TEMPLATES[k]['name']}»")
    doc.folder_id, doc.category_id = body.folder_id or None, body.category_id or None
    doc_svc.generate_cover(db, ctx, doc, None)
    ctx.audit("document.generate", "document", doc.id, new={"template": k, "doc": doc.doc_code})
    if not ctx.full_access:
        # nothing is issued without the Executive Director: the document waits for his approval
        from ..services import executive  # noqa: F401  (hook)
        doc.status = "under_review"
        name = lt_tpl.TEMPLATES[k]["name"]
        req = req_svc.create_request(db, ctx, type_code="document_issue", title=f"اعتماد إصدار {name}: {body.title}"[:500],
                                     description=summary or None, department_id=department_id, priority="normal",
                                     confidentiality_level_id=doc.confidentiality_level_id, custom_fields={}, source=("document", doc.id))
        db.add(RequestDocument(request_id=req.id, document_id=doc.id, link_role="main", linked_by=ctx.uid))
        db.flush()
        req_svc.submit_request(db, ctx, req)
        ctx.commit()
        return {"kind": "request", "id": doc.id, "document_id": doc.id, "doc_code": doc.doc_code,
                "request_id": req.id, "request_number": req.request_number}
    ctx.commit()
    return {"kind": "document", "id": doc.id, "document_id": doc.id, "doc_code": doc.doc_code}


@router.get("/generate/preview")
def preview_template(template_key: str, ctx: Ctx = Depends(get_ctx)):
    from ..services import letter_templates as lt_tpl
    if template_key not in lt_tpl.TEMPLATES:
        raise NotFound()
    return {"key": template_key, "name": lt_tpl.TEMPLATES[template_key]["name"]}


@router.post("/{lid}/issue")
def issue_letter(lid: str, ctx: Ctx = Depends(get_ctx)):
    db = ctx.db
    lt, doc = _load_letter(ctx, lid)
    if lt.department_id:
        ctx.require("letters.issue", lt.department_id, "letter", lt.id)
    else:
        ctx.require("letters.issue")
    if lt.direction not in ("outgoing", "internal"):
        raise Validation("الإصدار الرسمي يخص الخطابات الصادرة والداخلية")
    if lt.letter_number:
        raise Conflict("تم إصدار الخطاب مسبقًا")
    if not doc.current_version_id:
        raise Validation("لا توجد نسخة مرفوعة للخطاب")
    req = db.get(Request, lt.request_id) if lt.request_id else None
    if req and req.current_instance_id:
        active = db.execute(select(WorkflowInstanceStage).where(WorkflowInstanceStage.instance_id == req.current_instance_id,
                                                                WorkflowInstanceStage.status == "active",
                                                                WorkflowInstanceStage.kind == "issuance")).scalars().first()
        if not active:
            raise Conflict("لا يمكن الإصدار قبل الوصول إلى مرحلة الإصدار في مسار العمل (استكمال المراجعة والاعتمادات)")
    elif lt.status != "approved":
        raise Conflict("الخطاب غير معتمد بعد")
    _issue(db, ctx, lt, doc, req)
    ctx.commit()
    return {"letter_number": lt.letter_number}


# ------------------------------------------------------------------ cover ---
def cover_payload(db, c: CoverLetter, doc: Document) -> dict:
    from .settings_api import get_setting, public_settings
    from ..models import CoverTemplate
    tpl = db.get(CoverTemplate, c.template_id) if c.template_id else None
    snap = dict(c.snapshot or {})
    # outgoing (also covers generated before this rule): nothing readable on the cover; QR + barcode carry the code
    lt = db.get(Letter, c.letter_id) if c.letter_id else None
    if lt is None and snap.get("title") == "غلاف مرفق":
        lt = doc_svc._attachment_info(db, doc)[1]
    if lt is not None and lt.direction == "outgoing":
        snap.update({"sealed": True, "letter_number": None, "issuer": None, "source": None, "recipient": None})
        snap.pop("qr_value", None), snap.pop("barcode_value", None)
        code = lt.letter_number
        return {"id": c.id, "cover_no": c.cover_no, "revision": c.revision, "generated_at": iso(c.generated_at),
                "print_count": c.print_count, "snapshot": snap, "template": (tpl.config if tpl else doc_svc.DEFAULT_COVER_CONFIG),
                "qr_svg": qr_svg(code or snap.get("verify_url") or "", 150),
                "barcode_svg": code128_svg(lt.number_latin or oc.latin(code or "") or doc.doc_code, height=46, module=1.4, show_text=False),
                "branding": public_settings(db), "has_logo": bool(get_setting(db, "logo_file_id"))}
    return {"id": c.id, "cover_no": c.cover_no, "revision": c.revision, "generated_at": iso(c.generated_at),
            "print_count": c.print_count, "snapshot": snap, "template": (tpl.config if tpl else doc_svc.DEFAULT_COVER_CONFIG),
            "qr_svg": qr_svg(snap.get("verify_url") or "", 150), "barcode_svg": code128_svg(snap.get("barcode_value") or doc.doc_code, height=46, module=1.4),
            "branding": public_settings(db), "has_logo": bool(get_setting(db, "logo_file_id"))}


@router.get("/{lid}/cover")
def get_cover(lid: str, ctx: Ctx = Depends(get_ctx)):
    lt, doc = _load_letter(ctx, lid)
    c = ctx.db.execute(select(CoverLetter).where(CoverLetter.document_id == doc.id).order_by(CoverLetter.revision.desc())).scalars().first()
    if not c:
        raise NotFound("لم يتم إنشاء غلاف لهذا الخطاب بعد")
    return cover_payload(ctx.db, c, doc)


@router.get("/covers/by-document/{doc_id}")
def get_doc_cover(doc_id: str, ctx: Ctx = Depends(get_ctx)):
    doc = load_doc(ctx, doc_id)
    c = ctx.db.execute(select(CoverLetter).where(CoverLetter.document_id == doc.id).order_by(CoverLetter.revision.desc())).scalars().first()
    if not c:
        raise NotFound("لم يتم إنشاء غلاف لهذا المستند بعد")
    return cover_payload(ctx.db, c, doc)


class CoverIn(BaseModel):
    admin_notes: str | None = Field(default=None, max_length=500)


@router.post("/{lid}/cover")
def regenerate_cover(lid: str, body: CoverIn, ctx: Ctx = Depends(get_ctx)):
    lt, doc = _load_letter(ctx, lid)
    ctx.require("letters.cover.generate")
    c = doc_svc.generate_cover(ctx.db, ctx, doc, lt, body.admin_notes)
    ctx.commit()
    return cover_payload(ctx.db, c, doc)


@router.post("/covers/{cid}/printed")
def cover_printed(cid: str, ctx: Ctx = Depends(get_ctx)):
    c = ctx.db.get(CoverLetter, cid)
    if not c:
        raise NotFound()
    load_doc(ctx, c.document_id)
    c.print_count += 1
    ctx.audit("cover.print", "cover_letter", c.id, new={"count": c.print_count})
    ctx.commit()
    return {"print_count": c.print_count}


# --------------------------------------------------------------- dispatch ---
class DispatchIn(BaseModel):
    method: str = Field(pattern="^(internal_system|email|hand|courier|post|other)$")
    recipient_name: str | None = None
    recipient_org: str | None = None
    recipient_type: str = Field(default="external", pattern="^(internal|external)$")
    recipient_email: str | None = None
    recipient_address: str | None = None
    courier_name: str | None = None
    tracking_no: str | None = None
    notes: str | None = None
    status: str = Field(default="prepared", pattern="^(prepared|sent)$")


def _dispatch_perm(ctx: Ctx):
    ctx.require("letters.dispatch")


def _after_sent(db, ctx: Ctx, lt: Letter, d: DispatchRecord):
    if lt.status == "issued":
        lt.status = "dispatched"
    signals.activity(db, "letter", lt.id, "dispatched", f"إرسال ({d.method}) — المحاولة {d.attempt_no}", ctx.uid, request_id=lt.request_id)
    signals.emit(db, "letter.dispatched", {"letter_id": lt.id, "dispatch_id": d.id, "method": d.method})


@router.post("/{lid}/dispatches")
def create_dispatch(lid: str, body: DispatchIn, ctx: Ctx = Depends(get_ctx)):
    db = ctx.db
    lt, doc = _load_letter(ctx, lid)
    _dispatch_perm(ctx)
    if lt.status not in ("issued", "dispatched"):
        raise Conflict("يجب إصدار الخطاب رسميًا قبل الإرسال")
    if db.execute(select(DispatchRecord.id).where(DispatchRecord.letter_id == lt.id,
                                                  DispatchRecord.status.in_(("pending", "prepared", "sent", "awaiting_confirmation")))).first():
        raise Conflict("يوجد سجل إرسال قائم لهذا الخطاب؛ حدّث حالته أو أعد المحاولة بعد فشله")
    if body.method == "email":
        if not cfg.smtp_host:
            raise Validation("مزود البريد الإلكتروني غير مُعد في المنظومة؛ لا يمكن الإرسال بالبريد حاليًا", code="email_not_configured")
        if not body.recipient_email:
            raise Validation("حدد البريد الإلكتروني للمستلم")
    d = DispatchRecord(letter_id=lt.id, request_id=lt.request_id, attempt_no=1, method=body.method,
                       recipient_name=body.recipient_name or lt.contact_name, recipient_org=body.recipient_org or lt.external_entity,
                       recipient_type=body.recipient_type, recipient_email=body.recipient_email, recipient_address=body.recipient_address,
                       courier_name=body.courier_name, tracking_no=body.tracking_no, notes=body.notes, prepared_by=ctx.uid,
                       status=body.status)
    db.add(d)
    db.flush()
    if body.method == "email":
        db.add(EmailOutbox(to_address=body.recipient_email, subject=f"{lt.letter_number} — {lt.subject}"[:300],
                           body=f"مرسل من {cfg.public_base_url}\nرقم الخطاب: {lt.letter_number}", purpose="dispatch", related_id=d.id))
        d.status = "awaiting_confirmation"
    if d.status in ("sent", "awaiting_confirmation"):
        d.sent_by, d.sent_at = ctx.uid, utcnow()
        _after_sent(db, ctx, lt, d)
    ctx.audit("dispatch.create", "dispatch", d.id, new={"letter": lt.letter_number, "method": d.method, "status": d.status})
    ctx.commit()
    return row(d)


@dispatch_router.get("")
def list_dispatches(ctx: Ctx = Depends(get_ctx), page: Page = Depends(), status: str | None = None, method: str | None = None):
    _dispatch_perm(ctx)
    stmt = select(DispatchRecord, Letter).join(Letter, Letter.id == DispatchRecord.letter_id)
    if status:
        stmt = stmt.where(DispatchRecord.status == status)
    if method:
        stmt = stmt.where(DispatchRecord.method == method)
    rows, total = page.apply(ctx.db, stmt.order_by(DispatchRecord.updated_at.desc()))
    names = user_names(ctx.db, [d.sent_by for d, _ in rows])
    ids = [d.id for d, _ in rows]
    deliveries = {x.dispatch_id: x for x in ctx.db.execute(select(DeliveryRecord).where(DeliveryRecord.dispatch_id.in_(ids))).scalars()} if ids else {}
    retried = set(ctx.db.execute(select(DispatchRecord.previous_attempt_id).where(DispatchRecord.previous_attempt_id.in_(ids))).scalars()) if ids else set()
    return page.wrap([{**row(d), "sent_by_name": names.get(d.sent_by), "delivery": row(deliveries[d.id]) if d.id in deliveries else None,
                       "retried": d.id in retried,
                       "letter": {"id": lt.id, "letter_number": lt.letter_number, "subject": lt.subject}} for d, lt in rows], total)


@dispatch_router.get("/pending-letters")
def letters_awaiting_dispatch(ctx: Ctx = Depends(get_ctx)):
    _dispatch_perm(ctx)
    sub = select(DispatchRecord.letter_id).where(DispatchRecord.status.in_(("pending", "prepared", "sent", "awaiting_confirmation", "delivered")))
    rows = ctx.db.execute(select(Letter).where(Letter.status == "issued", Letter.id.notin_(sub)).order_by(Letter.issue_date)).scalars().all()
    return [{"id": lt.id, "letter_number": lt.letter_number, "subject": lt.subject, "external_entity": lt.external_entity,
             "sending_method": lt.sending_method, "issue_date": iso(lt.issue_date), "priority": lt.priority} for lt in rows]


class DispatchUpdate(BaseModel):
    status: str = Field(pattern="^(prepared|sent|awaiting_confirmation|failed|returned|cancelled)$")
    failure_reason: str | None = None
    tracking_no: str | None = None
    notes: str | None = None


_TRANSITIONS = {
    "pending": {"prepared", "sent", "cancelled"}, "prepared": {"sent", "cancelled", "awaiting_confirmation"},
    "sent": {"awaiting_confirmation", "failed", "returned"}, "awaiting_confirmation": {"failed", "returned", "sent"},
}


@dispatch_router.patch("/{did}")
def update_dispatch(did: str, body: DispatchUpdate, ctx: Ctx = Depends(get_ctx)):
    db = ctx.db
    _dispatch_perm(ctx)
    d = db.get(DispatchRecord, did)
    if not d:
        raise NotFound()
    lt = db.get(Letter, d.letter_id)
    if body.status not in _TRANSITIONS.get(d.status, set()):
        raise Conflict(f"لا يمكن الانتقال من الحالة {d.status} إلى {body.status}")
    if body.status in ("failed", "returned") and not body.failure_reason:
        raise Validation("اذكر سبب الفشل / الإرجاع")
    old = d.status
    d.status = body.status
    if body.tracking_no:
        d.tracking_no = body.tracking_no
    if body.notes:
        d.notes = body.notes
    if body.status in ("failed", "returned"):
        d.failure_reason = body.failure_reason
        signals.notify(db, [lt.prepared_by, lt.responsible_user_id], "dispatch.failed", f"تعذر تسليم الخطاب {lt.letter_number}",
                       body.failure_reason, link=f"/letters/{lt.id}", entity_type="letter", entity_id=lt.id, priority="high")
        signals.activity(db, "letter", lt.id, "dispatch_failed", f"فشل الإرسال (المحاولة {d.attempt_no})", ctx.uid,
                         request_id=lt.request_id, reason=body.failure_reason)
    if body.status == "sent" and not d.sent_at:
        d.sent_by, d.sent_at = ctx.uid, utcnow()
        _after_sent(db, ctx, lt, d)
    ctx.audit("dispatch.update", "dispatch", d.id, old={"status": old}, new={"status": d.status}, reason=body.failure_reason)
    ctx.commit()
    return row(d)


@dispatch_router.post("/{did}/retry")
def retry_dispatch(did: str, body: DispatchIn, ctx: Ctx = Depends(get_ctx)):
    """A failed/returned attempt is retried as a new record; the request is NOT recreated and history is kept."""
    db = ctx.db
    _dispatch_perm(ctx)
    prev = db.get(DispatchRecord, did)
    if not prev:
        raise NotFound()
    if prev.status not in ("failed", "returned"):
        raise Conflict("إعادة المحاولة متاحة بعد فشل الإرسال أو إرجاعه فقط")
    if db.execute(select(DispatchRecord.id).where(DispatchRecord.previous_attempt_id == prev.id)).first():
        raise Conflict("تمت إعادة المحاولة لهذا السجل بالفعل؛ تابع المحاولة الأحدث")
    if body.method == "email" and not cfg.smtp_host:
        raise Validation("مزود البريد الإلكتروني غير مُعد", code="email_not_configured")
    if body.method == "email" and not (body.recipient_email or prev.recipient_email):
        raise Validation("حدد البريد الإلكتروني للمستلم")
    lt = db.get(Letter, prev.letter_id)
    d = DispatchRecord(letter_id=lt.id, request_id=lt.request_id, attempt_no=prev.attempt_no + 1, previous_attempt_id=prev.id,
                       method=body.method, recipient_name=body.recipient_name or prev.recipient_name,
                       recipient_org=body.recipient_org or prev.recipient_org, recipient_type=body.recipient_type,
                       recipient_email=body.recipient_email or prev.recipient_email,
                       recipient_address=body.recipient_address or prev.recipient_address, courier_name=body.courier_name,
                       tracking_no=body.tracking_no, notes=body.notes, prepared_by=ctx.uid, status=body.status)
    db.add(d)
    db.flush()
    if body.method == "email":
        db.add(EmailOutbox(to_address=d.recipient_email, subject=f"{lt.letter_number} — {lt.subject}"[:300],
                           body=f"مرسل من {cfg.public_base_url}\nرقم الخطاب: {lt.letter_number}", purpose="dispatch", related_id=d.id))
        d.status = "awaiting_confirmation"
    if d.status in ("sent", "awaiting_confirmation"):
        d.sent_by, d.sent_at = ctx.uid, utcnow()
        _after_sent(db, ctx, lt, d)
    signals.activity(db, "letter", lt.id, "dispatch_retry", f"إعادة محاولة الإرسال (المحاولة {d.attempt_no})", ctx.uid, request_id=lt.request_id)
    ctx.audit("dispatch.retry", "dispatch", d.id, new={"attempt": d.attempt_no, "previous": prev.id})
    ctx.commit()
    return row(d)


@dispatch_router.post("/{did}/delivery")
async def confirm_delivery(did: str, ctx: Ctx = Depends(get_ctx), received_by_name: str = Form(None),
                           received_at: datetime = Form(None), recipient_reference_no: str = Form(None),
                           recipient_branch: str = Form(None), notes: str = Form(None),
                           evidence: UploadFile | None = File(None)):
    db = ctx.db
    _dispatch_perm(ctx)
    d = db.get(DispatchRecord, did)
    if not d:
        raise NotFound()
    if d.status not in ("sent", "awaiting_confirmation", "prepared"):
        raise Conflict("لا يمكن تأكيد التسليم في الحالة الحالية")
    lt = db.get(Letter, d.letter_id)
    main = db.get(Document, lt.document_id)
    ev_id = None
    if evidence is not None and evidence.filename:
        data = await evidence.read()
        ev = doc_svc.create_document(db, ctx, title=f"إيصال استلام — {lt.letter_number}", document_type_id=_type_id(db, "delivery_receipt", None),
                                     confidentiality_level_id=main.confidentiality_level_id, department_id=main.department_id,
                                     source="outgoing", owner_user_id=main.owner_user_id, access_manager_user_id=main.access_manager_user_id,
                                     file=(evidence.filename, data), change_description="إثبات التسليم",
                                     metadata={"recipient_reference_no": recipient_reference_no})
        db.add(DocumentRelationship(from_document_id=ev.id, to_document_id=main.id, relation_type="delivery_evidence", created_by=ctx.uid))
        if lt.request_id:
            db.add(RequestDocument(request_id=lt.request_id, document_id=ev.id, link_role="evidence", linked_by=ctx.uid))
        ev_id = ev.id
    if not (ev_id or recipient_reference_no or received_by_name):
        raise Validation("أدخل بيانات الاستلام (اسم المستلم أو رقم الوارد لدى الجهة) أو ارفع إيصال الاستلام")
    rec = DeliveryRecord(dispatch_id=d.id, received_by_name=received_by_name, received_at=received_at or utcnow(),
                         recipient_reference_no=recipient_reference_no, recipient_branch=recipient_branch,
                         evidence_document_id=ev_id, notes=notes, confirmed_by=ctx.uid)
    db.add(rec)
    if not d.sent_at:
        d.sent_by, d.sent_at = ctx.uid, utcnow()
    d.status = "delivered"
    lt.status = "delivered"
    signals.activity(db, "letter", lt.id, "delivered", "تأكيد التسليم" + (f" — رقم الوارد لدى الجهة: {recipient_reference_no}" if recipient_reference_no else ""),
                     ctx.uid, request_id=lt.request_id)
    signals.notify(db, [lt.prepared_by, lt.responsible_user_id], "delivery.confirmed", f"تم تسليم الخطاب {lt.letter_number}",
                   received_by_name, link=f"/letters/{lt.id}", entity_type="letter", entity_id=lt.id, exclude=ctx.uid)
    signals.emit(db, "letter.delivered", {"letter_id": lt.id, "dispatch_id": d.id, "recipient_reference_no": recipient_reference_no})
    ctx.audit("dispatch.delivered", "dispatch", d.id, new={"reference": recipient_reference_no, "evidence": ev_id})
    if lt.request_id:
        wf.complete_system_stage(db, ctx, db.get(Request, lt.request_id), "dispatch", "تم التسليم وتسجيل إثبات الاستلام")
    ctx.commit()
    return row(rec)


# ------------------------------------------------------------ verification --
@public_router.get("/verify/{ref}")
def verify(ref: str, http: HttpRequest, ctx: Ctx = Depends(public_ctx)):
    """Public QR verification: confirms registration and shows only non-sensitive identification data."""
    ip = ctx.ip or "?"
    if not rate_limiter.hit(f"verify:{ip}", 30, 60):
        raise AppError("محاولات كثيرة، حاول لاحقًا", "rate_limited", 429)
    ref = (ref or "").strip().upper()[:32]
    doc = ctx.db.execute(select(Document).where(Document.verify_ref == ref)).scalar_one_or_none()
    from ..core import audit
    audit.write([{"action": "qr_verification", "result": "success" if doc else "failure", "ip": ip, "target_type": "document",
                  "target_id": doc.id if doc else ref, "user_agent": http.headers.get("user-agent")}])
    if not doc:
        return {"valid": False, "message": "لا يوجد مستند مسجل بهذا المرجع"}
    from .settings_api import get_setting
    lt = ctx.db.execute(select(Letter).where(Letter.document_id == doc.id)).scalars().first()
    dt = ctx.db.get(DocumentType, doc.document_type_id)
    status_label = {"draft": "مسودة", "registered": "مسجل", "under_review": "قيد المراجعة", "official": "صادر رسميًا",
                    "archived": "مؤرشف", "disposed": "تم إتلافه وفق سياسة الاحتفاظ"}.get(doc.status, doc.status)
    return {
        "valid": True, "doc_code": doc.doc_code, "document_type": dt.name_ar if dt else None,
        "registered_at": iso(lt.registered_at if lt else doc.created_at), "status": status_label,
        "registering_entity": get_setting(ctx.db, "org_name"),
        "letter_number": lt.letter_number if lt else None,
        "direction": {"incoming": "وارد", "outgoing": "صادر", "internal": "داخلي"}.get(lt.direction) if lt else None,
        "notice": "هذه الصفحة تؤكد صحة تسجيل المستند فقط ولا تتيح الاطلاع على محتواه. للاطلاع يلزم تسجيل الدخول وامتلاك الصلاحية.",
    }


_ = (RequestType,)
