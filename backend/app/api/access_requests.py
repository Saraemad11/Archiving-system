"""Access Request Management: request, route, approve/reject/ask-info, temporary grants, revoke, bulk review."""
from __future__ import annotations

from datetime import timedelta

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import or_, select

from ..core import signals
from ..core.context import Ctx, get_ctx
from ..core.errors import Conflict, Forbidden, NotFound, Validation
from ..core.numbering import next_number
from ..models import AccessRequest, Document, DocumentAccessGrant, User, utcnow
from ..models.documents import DOC_ACTIONS
from ..services import doc_access
from .common import Page, iso, level_brief, level_map, row, user_names

router = APIRouter(prefix="/access-requests", tags=["access"])
REQUESTABLE = ("view_metadata", "view_original", "download", "print", "edit_metadata", "upload_version", "share")


def _reviewer(ctx: Ctx, doc: Document) -> str | None:
    for cand in (doc.access_manager_user_id, doc.owner_user_id):
        if cand:
            return cand
    from ..services.workflow import _unit_manager_users
    users = _unit_manager_users(ctx.db, ctx.org, doc.department_id)
    return users[0] if users else None


def _can_decide(ctx: Ctx, ar: AccessRequest, doc: Document) -> bool:
    if ar.requester_id == ctx.uid:
        return False  # no self-approval
    if ar.reviewer_user_id == ctx.uid:
        return True
    return doc_access.evaluate(ctx, doc, "manage_access").allowed


class AccessIn(BaseModel):
    document_id: str | None = None
    verify_ref: str | None = None
    reference: str | None = None  # what people actually know: document no., letter no. (e.g. ب99-هـ50-260908) or the cover reference
    actions: list[str] = Field(min_length=1)
    reason: str = Field(min_length=5)
    business_purpose: str | None = None
    duration_hours: int | None = Field(default=72, ge=1, le=24 * 365)


def _by_reference(db, ref: str):
    from ..models import Letter
    from ..services.outgoing_code import latin
    ref = ref.strip()
    doc = db.execute(select(Document).where((Document.doc_code == ref.upper()) | (Document.verify_ref == ref.upper()))).scalars().first()
    if doc:
        return doc
    lt = db.execute(select(Letter).where((Letter.letter_number == ref) | (Letter.number_latin == latin(ref)))).scalars().first()
    return db.get(Document, lt.document_id) if lt else None


@router.post("")
def create(body: AccessIn, ctx: Ctx = Depends(get_ctx)):
    db = ctx.db
    ctx.require("access.request")
    doc = None
    if body.document_id:
        doc = db.get(Document, body.document_id)
    elif body.verify_ref:  # the requester holds the printed cover (QR reference)
        doc = db.execute(select(Document).where(Document.verify_ref == body.verify_ref.strip().upper())).scalar_one_or_none()
    elif body.reference:
        doc = _by_reference(db, body.reference)
    if not doc or doc.status == "disposed":
        raise NotFound("المستند غير موجود")
    bad = [a for a in body.actions if a not in REQUESTABLE]
    if bad:
        raise Validation("صلاحيات غير قابلة للطلب", {"invalid": bad})
    missing = [a for a in body.actions if not doc_access.evaluate(ctx, doc, a).allowed]
    if not missing:
        raise Conflict("تملك بالفعل الصلاحيات المطلوبة")
    if db.execute(select(AccessRequest.id).where(AccessRequest.document_id == doc.id, AccessRequest.requester_id == ctx.uid,
                                                 AccessRequest.status.in_(("pending", "info_requested")))).first():
        raise Conflict("لديك طلب وصول قائم لهذا المستند")
    from .settings_api import get_setting
    max_days = int(get_setting(db, "max_temporary_access_days") or 30)
    if body.duration_hours and body.duration_hours > max_days * 24:
        raise Validation(f"أقصى مدة للوصول المؤقت {max_days} يومًا")
    ar = AccessRequest(request_no=next_number(db, "ACR"), requester_id=ctx.uid, document_id=doc.id, actions=sorted(set(missing)),
                       reason=body.reason, business_purpose=body.business_purpose, duration_hours=body.duration_hours,
                       status="pending", reviewer_user_id=_reviewer(ctx, doc))
    db.add(ar)
    db.flush()
    signals.notify(db, [ar.reviewer_user_id], "access.submitted", f"طلب وصول {ar.request_no} إلى {doc.doc_code}",
                   f"{ctx.user.display_name}: {body.reason[:200]}", link="/access-requests?box=review", entity_type="access_request",
                   entity_id=ar.id, exclude=ctx.uid)
    signals.activity(db, "document", doc.id, "access_requested", f"طلب وصول {ar.request_no} ({', '.join(ar.actions)})", ctx.uid)
    signals.emit(db, "access.requested", {"access_request_id": ar.id, "document_id": doc.id})
    ctx.audit("access.request", "document", doc.id, new={"request": ar.request_no, "actions": ar.actions, "hours": ar.duration_hours},
              reason=body.reason)
    ctx.commit()
    return {"id": ar.id, "request_no": ar.request_no, "routed_to": user_names(db, [ar.reviewer_user_id]).get(ar.reviewer_user_id)}


def _serialize(ctx: Ctx, items: list[AccessRequest]) -> list[dict]:
    db = ctx.db
    docs = {d.id: d for d in db.execute(select(Document).where(Document.id.in_([a.document_id for a in items]))).scalars()} if items else {}
    names = user_names(db, [a.requester_id for a in items] + [a.reviewer_user_id for a in items] + [a.decided_by for a in items])
    levels = level_map(db)
    grants = {g.id: g for g in db.execute(select(DocumentAccessGrant).where(
        DocumentAccessGrant.id.in_([a.grant_id for a in items if a.grant_id]))).scalars()} if items else {}
    out = []
    for a in items:
        d = docs.get(a.document_id)
        g = grants.get(a.grant_id)
        can_meta = d is not None and (doc_access.evaluate(ctx, d, "view_metadata", levels).allowed or a.requester_id == ctx.uid)
        out.append({**row(a), "requester_name": names.get(a.requester_id), "reviewer_name": names.get(a.reviewer_user_id),
                    "decided_by_name": names.get(a.decided_by),
                    "grant_expires_at": iso(g.expires_at) if g else None, "grant_revoked_at": iso(g.revoked_at) if g else None,
                    "document": {"id": d.id, "doc_code": d.doc_code, "title": d.title if can_meta else "— مستند مقيد —",
                                 "confidentiality": level_brief(levels.get(d.confidentiality_level_id))} if d else None,
                    "can_decide": a.status in ("pending", "info_requested") and d is not None and _can_decide(ctx, a, d)})
    return out


@router.get("")
def list_requests(ctx: Ctx = Depends(get_ctx), page: Page = Depends(), box: str = "mine", status: str | None = None):
    stmt = select(AccessRequest)
    if box == "mine":
        stmt = stmt.where(AccessRequest.requester_id == ctx.uid)
    elif box == "review":
        managed = select(Document.id).where(or_(Document.access_manager_user_id == ctx.uid, Document.owner_user_id == ctx.uid))
        conds = [AccessRequest.reviewer_user_id == ctx.uid, AccessRequest.document_id.in_(managed)]
        units = ctx.units_for("access.approve")
        if units is None:
            conds.append(AccessRequest.id.is_not(None))
        elif units:
            conds.append(AccessRequest.document_id.in_(select(Document.id).where(Document.department_id.in_(units))))
        stmt = stmt.where(or_(*conds), AccessRequest.requester_id != ctx.uid)
    else:
        raise Validation("box غير صالح")
    if status:
        stmt = stmt.where(AccessRequest.status.in_(status.split(",")))
    rows, total = page.apply(ctx.db, stmt.order_by(AccessRequest.created_at.desc()))
    items = [r[0] for r in rows]
    if box == "review":
        items = [a for a in items if a.reviewer_user_id == ctx.uid or _can_decide(ctx, a, ctx.db.get(Document, a.document_id))]
    return page.wrap(_serialize(ctx, items), total)


@router.get("/{aid}")
def get_request(aid: str, ctx: Ctx = Depends(get_ctx)):
    ar = ctx.db.get(AccessRequest, aid)
    if not ar:
        raise NotFound()
    doc = ctx.db.get(Document, ar.document_id)
    if ar.requester_id != ctx.uid and not _can_decide(ctx, ar, doc):
        raise NotFound()
    return _serialize(ctx, [ar])[0]


class DecideIn(BaseModel):
    decision: str = Field(pattern="^(approve|reject|request_info)$")
    reason: str = Field(min_length=3)
    actions: list[str] | None = None
    duration_hours: int | None = Field(default=None, ge=1, le=24 * 365)
    permanent: bool = False


def _decide(ctx: Ctx, ar: AccessRequest, body: DecideIn) -> None:
    db = ctx.db
    doc = db.get(Document, ar.document_id)
    if ar.status not in ("pending", "info_requested"):
        raise Conflict("تم البت في هذا الطلب")
    if not _can_decide(ctx, ar, doc):
        ctx.deny("access.decide", "access_request", ar.id)
        raise Forbidden("لست الجهة المختصة بالبت في هذا الطلب")
    now = utcnow()
    if body.decision == "request_info":
        ar.status, ar.info_note = "info_requested", body.reason
        signals.notify(db, [ar.requester_id], "access.rejected", f"مطلوب معلومات إضافية لطلب الوصول {ar.request_no}", body.reason,
                       link="/access-requests", entity_type="access_request", entity_id=ar.id)
        ctx.audit("access.request_info", "access_request", ar.id, reason=body.reason)
        return
    ar.decided_by, ar.decided_at, ar.decision_reason = ctx.uid, now, body.reason
    if body.decision == "reject":
        ar.status = "rejected"
        signals.notify(db, [ar.requester_id], "access.rejected", f"رُفض طلب الوصول {ar.request_no}", body.reason,
                       link="/access-requests", entity_type="access_request", entity_id=ar.id)
        signals.activity(db, "document", doc.id, "access_rejected", f"رفض طلب الوصول {ar.request_no}", ctx.uid, reason=body.reason)
        ctx.audit("access.reject", "access_request", ar.id, reason=body.reason)
        return
    actions = body.actions or ar.actions
    if not set(actions) <= set(ar.actions) or any(a not in DOC_ACTIONS for a in actions):
        raise Validation("لا يمكن منح صلاحيات أوسع مما طُلب")
    if body.permanent:
        if not (ctx.can("access.manage_temporary", doc.department_id) if doc.department_id else ctx.can_any_scope("access.manage_temporary")):
            raise Forbidden("منح وصول دائم يتطلب صلاحية إدارة الصلاحيات المؤقتة/الدائمة")
        hours = None
    else:
        hours = body.duration_hours or ar.duration_hours or 72  # temporary requests never become permanent implicitly
    g = DocumentAccessGrant(document_id=doc.id, grantee_type="user", grantee_id=ar.requester_id, actions=sorted(set(actions)),
                            expires_at=now + timedelta(hours=hours) if hours else None, source="access_request", source_id=ar.id,
                            granted_by=ctx.uid)
    db.add(g)
    db.flush()
    ar.status, ar.grant_id = "approved", g.id
    signals.notify(db, [ar.requester_id], "access.approved", f"تمت الموافقة على طلب الوصول {ar.request_no}",
                   f"الصلاحيات: {', '.join(g.actions)}" + (f" — حتى {g.expires_at:%Y-%m-%d %H:%M} UTC" if g.expires_at else " — دائمة"),
                   link=f"/documents/{doc.id}", entity_type="document", entity_id=doc.id)
    signals.activity(db, "document", doc.id, "access_granted", f"الموافقة على طلب الوصول {ar.request_no}", ctx.uid, reason=body.reason,
                     new={"actions": g.actions, "expires_at": iso(g.expires_at)})
    signals.emit(db, "access.approved", {"access_request_id": ar.id, "grant_id": g.id})
    ctx.audit("access.approve", "access_request", ar.id, new={"grant": g.id, "actions": g.actions, "expires_at": iso(g.expires_at)},
              reason=body.reason)


@router.post("/{aid}/decide")
def decide(aid: str, body: DecideIn, ctx: Ctx = Depends(get_ctx)):
    ar = ctx.db.get(AccessRequest, aid)
    if not ar:
        raise NotFound()
    _decide(ctx, ar, body)
    ctx.commit()
    return {"ok": True, "status": ar.status}


class BulkIn(BaseModel):
    ids: list[str] = Field(min_length=1, max_length=200)
    decision: str = Field(pattern="^(approve|reject)$")
    reason: str = Field(min_length=3)


@router.post("/bulk-decide")
def bulk(body: BulkIn, ctx: Ctx = Depends(get_ctx)):
    results = {}
    for aid in body.ids:
        ar = ctx.db.get(AccessRequest, aid)
        try:
            if not ar:
                raise NotFound()
            with ctx.db.begin_nested():
                _decide(ctx, ar, DecideIn(decision=body.decision, reason=body.reason))
            results[aid] = "ok"
        except Exception as e:  # each item is checked independently
            results[aid] = getattr(e, "message", str(e))
    ctx.commit()
    return {"results": results}


class RespondIn(BaseModel):
    note: str = Field(min_length=3)


@router.post("/{aid}/respond")
def respond(aid: str, body: RespondIn, ctx: Ctx = Depends(get_ctx)):
    ar = ctx.db.get(AccessRequest, aid)
    if not ar or ar.requester_id != ctx.uid:
        raise NotFound()
    if ar.status != "info_requested":
        raise Conflict("لا يوجد طلب معلومات قائم")
    ar.status = "pending"
    ar.business_purpose = ((ar.business_purpose or "") + f"\n[رد على طلب المعلومات] {body.note}").strip()
    signals.notify(ctx.db, [ar.reviewer_user_id], "access.submitted", f"تم الرد على طلب المعلومات {ar.request_no}", body.note,
                   link="/access-requests?box=review", entity_type="access_request", entity_id=ar.id)
    ctx.audit("access.respond", "access_request", ar.id, reason=body.note)
    ctx.commit()
    return {"ok": True}


@router.post("/{aid}/cancel")
def cancel(aid: str, ctx: Ctx = Depends(get_ctx)):
    ar = ctx.db.get(AccessRequest, aid)
    if not ar or ar.requester_id != ctx.uid:
        raise NotFound()
    if ar.status not in ("pending", "info_requested"):
        raise Conflict("لا يمكن إلغاء الطلب في حالته الحالية")
    ar.status = "cancelled"
    ctx.audit("access.cancel", "access_request", ar.id)
    ctx.commit()
    return {"ok": True}


_ = User
