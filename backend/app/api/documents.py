"""Archive center: documents, versions, secure viewing, download tokens, grants, archiving, disposal."""
from __future__ import annotations

import difflib
import json
from datetime import date, timedelta

from fastapi import APIRouter, Depends, File, Form, Query, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import and_, or_, select

from ..core import files as fstore
from ..core import signals
from ..core.context import Ctx, get_ctx, require_recent_mfa
from ..core.crypto import random_token, sha256_hex
from ..core.errors import Conflict, Forbidden, NotFound, Validation
from ..models import (AccessRequest, ArchiveRecord, CoverLetter, Document, DocumentAccessGrant, DocumentRelationship,
                      DocumentText, DocumentType, DocumentVersion, FileAccessToken, Letter, Request, RequestDocument,
                      StoredFile, User, utcnow)
from ..models.documents import DOC_ACTIONS
from ..services import doc_access
from ..services import ocr as ocr_svc
from ..services import documents as doc_svc
from ..services import workflow as wf
from .common import Page, iso, level_brief, level_map, like, row, type_map, unit_names, user_names

router = APIRouter(prefix="/documents", tags=["documents"])
files_router = APIRouter(tags=["documents"])


def load_doc(ctx: Ctx, doc_id: str, action: str = "view_metadata") -> Document:
    doc = ctx.db.get(Document, doc_id)
    if not doc:
        raise NotFound()
    d = doc_access.evaluate(ctx, doc, action)
    if not d.allowed:
        ctx.deny(f"document:{action}", "document", doc_id, d.reason)
        if action == "view_metadata":
            raise NotFound()  # do not reveal existence
        raise Forbidden(d.reason, "document_access_denied", {"action": action})
    return doc


def doc_brief(doc: Document, levels, types, units, users) -> dict:
    t = types.get(doc.document_type_id)
    return {
        "id": doc.id, "doc_code": doc.doc_code, "title": doc.title, "status": doc.status, "source": doc.source,
        "document_type": {"id": t.id, "name_ar": t.name_ar, "code": t.code} if t else None,
        "confidentiality": level_brief(levels.get(doc.confidentiality_level_id)),
        "department": {"id": doc.department_id, "name": units.get(doc.department_id)} if doc.department_id else None,
        "owner": {"id": doc.owner_user_id, "name": users.get(doc.owner_user_id)} if doc.owner_user_id else None,
        "doc_date": iso(doc.doc_date), "created_at": iso(doc.created_at), "updated_at": iso(doc.updated_at),
        "page_count": doc.page_count, "is_locked": doc.is_locked,
    }


@router.get("")
def list_documents(ctx: Ctx = Depends(get_ctx), page: Page = Depends(), q: str | None = None,
                   type_id: str | None = None, level_id: str | None = None, department_id: str | None = None,
                   status: str | None = None, source: str | None = None, date_from: date | None = None,
                   date_to: date | None = None, party: str | None = None, sort: str = "-created_at",
                   content: bool = False):
    db = ctx.db
    stmt = select(Document).where(doc_access.visible_filter(ctx))
    if status:
        stmt = stmt.where(Document.status == status)
    else:
        stmt = stmt.where(Document.status != "disposed")
    if type_id:
        stmt = stmt.where(Document.document_type_id == type_id)
    if level_id:
        stmt = stmt.where(Document.confidentiality_level_id == level_id)
    if department_id:
        stmt = stmt.where(Document.department_id == department_id)
    if source:
        stmt = stmt.where(Document.source == source)
    if date_from:
        stmt = stmt.where(Document.created_at >= date_from)
    if date_to:
        stmt = stmt.where(Document.created_at < date_to + timedelta(days=1))
    if party:
        stmt = stmt.where(Document.id.in_(select(Letter.document_id).where(
            or_(Letter.external_entity.ilike(like(party)), Letter.contact_name.ilike(like(party))))))
    if q:
        pat = like(q)
        conds = [Document.title.ilike(pat), Document.doc_code.ilike(pat), Document.verify_ref == q.strip().upper(),
                 Document.summary.ilike(pat),
                 Document.id.in_(select(Letter.document_id).where(or_(Letter.letter_number.ilike(pat), Letter.subject.ilike(pat),
                                                                       Letter.external_entity.ilike(pat), Letter.external_ref_number.ilike(pat)))),
                 Document.id.in_(select(ArchiveRecord.document_id).where(ArchiveRecord.archive_number.ilike(pat)))]
        if content:
            # full-text matches are kept only for documents whose original the caller may open (checked below)
            conds.append(Document.id.in_(select(DocumentText.document_id).where(DocumentText.text.ilike(pat))))
        stmt = stmt.where(or_(*conds))
    order = {"-created_at": Document.created_at.desc(), "created_at": Document.created_at.asc(), "title": Document.title.asc(),
             "doc_code": Document.doc_code.desc()}.get(sort, Document.created_at.desc())
    rows, total = page.apply(db, stmt.order_by(order))
    docs = [r[0] for r in rows]
    levels, types = level_map(db), type_map(db)
    if q and content:
        filtered = []
        for d in docs:
            title_hit = q.lower() in (d.title or "").lower() or q.lower() in d.doc_code.lower()
            if title_hit or doc_access.evaluate(ctx, d, "view_original", levels).allowed:
                filtered.append(d)
        docs = filtered
    units = unit_names(db, [d.department_id for d in docs])
    users = user_names(db, [d.owner_user_id for d in docs])
    return page.wrap([doc_brief(d, levels, types, units, users) for d in docs], total)


@router.post("")
async def upload_document(ctx: Ctx = Depends(get_ctx), file: UploadFile = File(...), title: str = Form(...),
                          document_type_id: str = Form(...), confidentiality_level_id: str = Form(None),
                          department_id: str = Form(None), summary: str = Form(None), doc_date: date = Form(None),
                          metadata: str = Form("{}"), request_id: str = Form(None), folder_id: str = Form(None),
                          category_id: str = Form(None), reference_no: str = Form(None)):
    ctx.require("archive.upload", department_id) if department_id else ctx.require("archive.upload")
    from .letters import _check_folder
    _check_folder(ctx.db, folder_id, category_id)  # as in the previous system: a folder is required once folders exist
    try:
        meta = json.loads(metadata or "{}")
    except json.JSONDecodeError:
        raise Validation("صيغة الحقول الإضافية غير صحيحة")
    data = await file.read()
    doc = doc_svc.create_document(ctx.db, ctx, title=title, document_type_id=document_type_id,
                                  confidentiality_level_id=confidentiality_level_id, department_id=department_id,
                                  summary=summary, doc_date=doc_date,
                                  metadata={**meta, **({"reference_no": reference_no.strip()} if reference_no and reference_no.strip() else {})},
                                  file=(file.filename, data))
    doc.folder_id, doc.category_id = folder_id or None, category_id or None
    if request_id:
        req = ctx.db.get(Request, request_id)
        if not req:
            raise Validation("الطلب غير موجود")
        ctx.db.add(RequestDocument(request_id=req.id, document_id=doc.id, link_role="attachment", linked_by=ctx.uid))
        signals.activity(ctx.db, "request", req.id, "document_linked", f"إرفاق المستند {doc.doc_code}", ctx.uid, request_id=req.id)
    ctx.commit()
    return {"id": doc.id, "doc_code": doc.doc_code}


@router.post("/batch")
async def batch_upload(ctx: Ctx = Depends(get_ctx), files: list[UploadFile] = File(...), document_type_id: str = Form(...),
                       confidentiality_level_id: str = Form(None), department_id: str = Form(None), title_prefix: str = Form("")):
    """Batch registration: one document per file (title from the file name). Each file is processed independently;
    a rejected file (scan/type) does not stop the others. Duplicates (same SHA-256 elsewhere) are reported."""
    ctx.require("archive.upload", department_id) if department_id else ctx.require("archive.upload")
    if len(files) > 50:
        raise Validation("الحد الأقصى 50 ملفًا في الدفعة الواحدة")
    results = []
    for f in files:
        name = (f.filename or "file").rsplit("/", 1)[-1]
        data = await f.read()
        try:
            with ctx.db.begin_nested():
                title = (title_prefix + " " if title_prefix else "") + name.rsplit(".", 1)[0]
                doc = doc_svc.create_document(ctx.db, ctx, title=title.strip(), document_type_id=document_type_id,
                                              confidentiality_level_id=confidentiality_level_id, department_id=department_id,
                                              file=(name, data))
                dup = getattr(doc, "_last_duplicate_of", None)
            results.append({"file": name, "ok": True, "id": doc.id, "doc_code": doc.doc_code, "duplicate_of": dup})
        except Exception as e:  # report per file, keep going
            results.append({"file": name, "ok": False, "error": getattr(e, "message", "تعذر معالجة الملف")})
    ctx.audit("document.batch_upload", "document", None, new={"files": len(files), "ok": sum(r["ok"] for r in results)})
    ctx.commit()
    return {"results": results}


@router.get("/{doc_id}")
def get_document(doc_id: str, ctx: Ctx = Depends(get_ctx)):
    db = ctx.db
    doc = load_doc(ctx, doc_id)
    levels, types = level_map(db), type_map(db)
    perms = doc_access.allowed_actions(ctx, doc, levels)
    versions = list(db.execute(select(DocumentVersion).where(DocumentVersion.document_id == doc.id).order_by(DocumentVersion.version_no.desc())).scalars())
    files = {f.id: f for f in db.execute(select(StoredFile).where(StoredFile.id.in_([v.file_id for v in versions]))).scalars()} if versions else {}
    users = user_names(db, [doc.owner_user_id, doc.access_manager_user_id, doc.created_by] + [v.uploaded_by for v in versions])
    units = unit_names(db, [doc.department_id])
    letter = db.execute(select(Letter).where(Letter.document_id == doc.id)).scalars().first()
    arc = db.execute(select(ArchiveRecord).where(ArchiveRecord.document_id == doc.id)).scalar_one_or_none()
    covers = list(db.execute(select(CoverLetter).where(CoverLetter.document_id == doc.id).order_by(CoverLetter.revision.desc())).scalars())
    req_links = db.execute(select(RequestDocument, Request).join(Request, Request.id == RequestDocument.request_id).where(
        RequestDocument.document_id == doc.id)).all()
    rels = db.execute(select(DocumentRelationship).where(or_(DocumentRelationship.from_document_id == doc.id,
                                                              DocumentRelationship.to_document_id == doc.id))).scalars().all()
    rel_docs = {d.id: d for d in db.execute(select(Document).where(Document.id.in_(
        [r.from_document_id for r in rels] + [r.to_document_id for r in rels]))).scalars()} if rels else {}
    related = []
    for r in rels:
        other_id = r.to_document_id if r.from_document_id == doc.id else r.from_document_id
        other = rel_docs.get(other_id)
        if other and doc_access.evaluate(ctx, other, "view_metadata", levels).allowed:
            related.append({"relation": r.relation_type, "direction": "out" if r.from_document_id == doc.id else "in",
                            "document": {"id": other.id, "doc_code": other.doc_code, "title": other.title}})
    t = types.get(doc.document_type_id)
    out = doc_brief(doc, levels, types, units, users)
    out.update({
        "summary": doc.summary, "verify_ref": doc.verify_ref, "metadata_fields": doc.metadata_fields,
        "fields_schema": t.fields_schema if t else [], "legal_hold": doc.legal_hold,
        "access_manager": {"id": doc.access_manager_user_id, "name": users.get(doc.access_manager_user_id)},
        "created_by": {"id": doc.created_by, "name": users.get(doc.created_by)},
        "current_version_id": doc.current_version_id, "official_version_id": doc.official_version_id,
        "permissions": perms,
        "versions": [{
            "id": v.id, "version_no": v.version_no, "uploaded_by": users.get(v.uploaded_by), "uploaded_at": iso(v.uploaded_at),
            "change_description": v.change_description, "review_status": v.review_status, "approval_status": v.approval_status,
            "is_official": v.is_official, "is_draft": v.is_draft,
            "file": {"name": files[v.file_id].original_name if perms["view_original"] else None, "mime": files[v.file_id].mime,
                     "size": files[v.file_id].size, "pages": files[v.file_id].page_count,
                     "scan_status": files[v.file_id].scan_status} if v.file_id in files else None,
        } for v in versions],
        "letter": {"id": letter.id, "direction": letter.direction, "letter_number": letter.letter_number,
                   "status": letter.status} if letter else None,
        "archive": row(arc) if arc else None,
        "covers": [{"id": c.id, "cover_no": c.cover_no, "revision": c.revision, "generated_at": iso(c.generated_at)} for c in covers],
        "requests": [{"id": rq.id, "request_number": rq.request_number, "title": rq.title, "status": rq.status,
                      "link_role": rd.link_role} for rd, rq in req_links],
        "related": related,
        "completeness": doc_svc.completeness(db, doc),
        "ocr_status": ocr_svc.status_for(db, doc.current_version_id) if doc.current_version_id else None,
    })
    ctx.audit("document.view_metadata", "document", doc.id)
    ctx.commit()
    return out


class DocUpdate(BaseModel):
    title: str | None = Field(default=None, max_length=500)
    summary: str | None = None
    confidentiality_level_id: str | None = None
    department_id: str | None = None
    owner_user_id: str | None = None
    access_manager_user_id: str | None = None
    doc_date: date | None = None
    metadata_fields: dict | None = None
    reason: str | None = None


@router.patch("/{doc_id}")
def update_document(doc_id: str, body: DocUpdate, ctx: Ctx = Depends(get_ctx)):
    doc = load_doc(ctx, doc_id, "edit_metadata")
    data = body.model_dump(exclude_unset=True)
    reason = data.pop("reason", None)
    if not data:
        raise Validation("لا توجد تغييرات")
    sensitive = {"confidentiality_level_id", "owner_user_id", "access_manager_user_id", "department_id"}
    if sensitive & set(data) and not doc_access.evaluate(ctx, doc, "manage_access").allowed:
        raise Forbidden("تغيير درجة السرية أو المالك أو مسؤول الصلاحيات يتطلب صلاحية إدارة الوصول للمستند")
    if sensitive & set(data) and not reason:
        raise Validation("اذكر سبب تغيير درجة السرية / الملكية")
    if "metadata_fields" in data:
        doc_svc._validate_fields(ctx.db.get(DocumentType, doc.document_type_id), data["metadata_fields"] or {})
    old = {k: iso(getattr(doc, k)) for k in data}
    for k, v in data.items():
        setattr(doc, k, v)
    new = {k: iso(v) for k, v in data.items()}
    signals.activity(ctx.db, "document", doc.id, "metadata_updated", "تعديل البيانات التعريفية", ctx.uid, old=old, new=new, reason=reason)
    ctx.audit("document.edit_metadata", "document", doc.id, old=old, new=new, reason=reason)
    ctx.commit()
    return {"ok": True}


@router.post("/{doc_id}/versions")
async def upload_version(doc_id: str, ctx: Ctx = Depends(get_ctx), file: UploadFile = File(...),
                         change_description: str = Form(...)):
    doc = load_doc(ctx, doc_id, "upload_version")
    data = await file.read()
    v = doc_svc.add_version(ctx.db, ctx, doc, file.filename, data, change_description)
    if doc.status in ("registered", "draft"):
        doc.status = "under_review" if doc.source == "outgoing" else doc.status
    ctx.commit()
    return {"id": v.id, "version_no": v.version_no, "duplicate_of": getattr(v, "_duplicate_of", None)}


def _version(ctx: Ctx, doc: Document, vid: str) -> tuple[DocumentVersion, StoredFile]:
    v = ctx.db.get(DocumentVersion, vid)
    if not v or v.document_id != doc.id:
        raise NotFound()
    return v, ctx.db.get(StoredFile, v.file_id)


def _wm_lines(ctx: Ctx, doc: Document) -> list[str]:
    lv = ctx.db.get(doc_access.ConfidentialityLevel, doc.confidentiality_level_id)
    return [ctx.user.username, f"UID {ctx.uid[-8:]}", utcnow().strftime("%Y-%m-%d %H:%M UTC"), doc.doc_code,
            (lv.code.upper() if lv else "")]


@router.get("/{doc_id}/versions/{vid}/pages/{page_no}")
def view_page(doc_id: str, vid: str, page_no: int, ctx: Ctx = Depends(get_ctx)):
    doc = load_doc(ctx, doc_id, "view_original")
    v, sf = _version(ctx, doc, vid)
    lv = ctx.db.get(doc_access.ConfidentialityLevel, doc.confidentiality_level_id)
    from .settings_api import get_setting
    img = fstore.page_image(sf, fstore.read(sf), page_no)
    if (lv and lv.watermark) or get_setting(ctx.db, "watermark_all_views"):
        img = fstore.apply_watermark(img, _wm_lines(ctx, doc), strong=lv.rank >= 4 if lv else False)
    if page_no == 0:
        ctx.audit("document.view_original", "document", doc.id, new={"version": v.version_no, "watermarked": bool(lv and lv.watermark)})
        ctx.commit()
    return Response(fstore.to_png(img), media_type="image/png",
                    headers={"Cache-Control": "no-store, private", "Content-Disposition": "inline"})


class TokenIn(BaseModel):
    purpose: str = Field(pattern="^(download|print)$")


@router.post("/{doc_id}/versions/{vid}/token")
def file_token(doc_id: str, vid: str, body: TokenIn, ctx: Ctx = Depends(get_ctx)):
    doc = load_doc(ctx, doc_id, body.purpose)
    v, sf = _version(ctx, doc, vid)
    lv = ctx.db.get(doc_access.ConfidentialityLevel, doc.confidentiality_level_id)
    if lv and lv.rank >= 4:
        require_recent_mfa(ctx)
    tok = random_token(32)
    ctx.db.add(FileAccessToken(token_hash=sha256_hex(tok), user_id=ctx.uid, version_id=v.id, purpose=body.purpose,
                               expires_at=utcnow() + timedelta(seconds=60), ip=ctx.ip))
    ctx.commit()
    return {"url": f"/api/v1/files/{tok}", "expires_in": 60}


@files_router.get("/files/{token}")
def fetch_file(token: str, ctx: Ctx = Depends(get_ctx)):
    """Single-use, 60-second link; the session must belong to the same user who obtained it."""
    t = ctx.db.execute(select(FileAccessToken).where(FileAccessToken.token_hash == sha256_hex(token))).scalar_one_or_none()
    if not t or t.used_at or t.expires_at <= utcnow() or t.user_id != ctx.uid:
        ctx.deny("file_token_invalid", "file_token", None)
        raise Forbidden("رابط التنزيل غير صالح أو منتهي", "invalid_token")
    t.used_at = utcnow()
    v = ctx.db.get(DocumentVersion, t.version_id)
    doc = ctx.db.get(Document, v.document_id)
    d = doc_access.evaluate(ctx, doc, t.purpose)  # re-check at use time
    if not d.allowed:
        ctx.commit()
        raise Forbidden(d.reason)
    sf = ctx.db.get(StoredFile, v.file_id)
    data = fstore.read(sf)
    lv = ctx.db.get(doc_access.ConfidentialityLevel, doc.confidentiality_level_id)
    name = f"{doc.doc_code}-v{v.version_no}"
    if (lv and lv.watermark) or t.purpose == "print":
        if sf.mime == "application/pdf" or sf.mime in fstore.IMAGE_MIMES:
            data, mime, name = fstore.stamped_pdf(sf, data, _wm_lines(ctx, doc)), "application/pdf", name + ".pdf"
        else:
            mime = sf.mime
            name += "." + sf.original_name.rsplit(".", 1)[-1]
    else:
        mime = sf.mime
        name += "." + sf.original_name.rsplit(".", 1)[-1]
    ctx.audit(f"document.{t.purpose}", "document", doc.id, new={"version": v.version_no, "watermarked": mime == "application/pdf" and bool(lv and lv.watermark)})
    signals.activity(ctx.db, "document", doc.id, t.purpose, ("تنزيل" if t.purpose == "download" else "طباعة") + f" الإصدار {v.version_no}", ctx.uid)
    ctx.commit()
    disp = "inline" if t.purpose == "print" else "attachment"
    return Response(data, media_type=mime, headers={"Content-Disposition": f'{disp}; filename="{name}"',
                                                    "Cache-Control": "no-store, private", "X-Content-Type-Options": "nosniff"})


@router.get("/{doc_id}/compare")
def compare_versions(doc_id: str, a: str, b: str, ctx: Ctx = Depends(get_ctx)):
    doc = load_doc(ctx, doc_id, "view_original")
    va, _ = _version(ctx, doc, a)
    vb, _ = _version(ctx, doc, b)
    ta = ctx.db.get(DocumentText, va.id)
    tb = ctx.db.get(DocumentText, vb.id)
    meta = [{"field": f, "a": iso(getattr(va, f)), "b": iso(getattr(vb, f))} for f in
            ("version_no", "uploaded_at", "change_description", "review_status", "approval_status", "is_official")]
    diff = None
    if ta and tb:
        diff = list(difflib.unified_diff(ta.text.splitlines(), tb.text.splitlines(), f"v{va.version_no}", f"v{vb.version_no}", lineterm="", n=1))[:800]
    return {"metadata": meta, "text_diff": diff, "text_available": bool(ta and tb)}


@router.get("/{doc_id}/activity")
def doc_activity(doc_id: str, ctx: Ctx = Depends(get_ctx)):
    from ..models import ActivityEvent
    doc = load_doc(ctx, doc_id)
    evs = ctx.db.execute(select(ActivityEvent).where(ActivityEvent.entity_type == "document", ActivityEvent.entity_id == doc.id)
                         .order_by(ActivityEvent.created_at.desc()).limit(300)).scalars().all()
    names = user_names(ctx.db, [e.actor_id for e in evs])
    return [{"id": e.id, "action": e.action, "summary": e.summary, "actor": names.get(e.actor_id), "reason": e.reason,
             "old": e.old_value, "new": e.new_value, "at": iso(e.created_at)} for e in evs]


# ----------------------------------------------------------------- grants ---
@router.get("/{doc_id}/access")
def doc_access_info(doc_id: str, ctx: Ctx = Depends(get_ctx)):
    doc = load_doc(ctx, doc_id, "manage_access")
    grants = ctx.db.execute(select(DocumentAccessGrant).where(DocumentAccessGrant.document_id == doc.id)
                            .order_by(DocumentAccessGrant.granted_at.desc())).scalars().all()
    reqs = ctx.db.execute(select(AccessRequest).where(AccessRequest.document_id == doc.id)
                          .order_by(AccessRequest.created_at.desc())).scalars().all()
    names = user_names(ctx.db, [g.grantee_id for g in grants if g.grantee_type == "user"] + [g.granted_by for g in grants]
                       + [r.requester_id for r in reqs])
    units = unit_names(ctx.db, [g.grantee_id for g in grants if g.grantee_type == "org_unit"])
    now = utcnow()
    return {
        "grants": [{**row(g), "grantee_name": names.get(g.grantee_id) or units.get(g.grantee_id) or g.grantee_id,
                    "granted_by_name": names.get(g.granted_by),
                    "active": g.revoked_at is None and (g.expires_at is None or g.expires_at > now)} for g in grants],
        "requests": [{**row(r), "requester_name": names.get(r.requester_id)} for r in reqs],
    }


class GrantIn(BaseModel):
    grantee_type: str = Field(pattern="^(user|org_unit|role)$")
    grantee_id: str
    actions: list[str]
    expires_at: str | None = None
    hours: int | None = Field(default=None, ge=1, le=24 * 365)
    reason: str = Field(min_length=3)


@router.post("/{doc_id}/grants")
def add_grant(doc_id: str, body: GrantIn, ctx: Ctx = Depends(get_ctx)):
    doc = load_doc(ctx, doc_id, "manage_access")
    bad = [a for a in body.actions if a not in DOC_ACTIONS]
    if bad or not body.actions:
        raise Validation("صلاحيات غير صالحة", {"invalid": bad})
    if body.grantee_type == "user" and body.grantee_id == ctx.uid:
        raise Validation("لا يمكنك منح نفسك صلاحيات")
    exp = utcnow() + timedelta(hours=body.hours) if body.hours else None
    g = DocumentAccessGrant(document_id=doc.id, grantee_type=body.grantee_type, grantee_id=body.grantee_id,
                            actions=sorted(set(body.actions)), expires_at=exp, source="manual", granted_by=ctx.uid)
    ctx.db.add(g)
    ctx.db.flush()
    signals.activity(ctx.db, "document", doc.id, "access_granted", f"منح صلاحيات ({', '.join(g.actions)})", ctx.uid, reason=body.reason)
    if body.grantee_type == "user":
        signals.notify(ctx.db, [body.grantee_id], "access.approved", f"تم منحك صلاحية على المستند {doc.doc_code}",
                       ", ".join(g.actions), link=f"/documents/{doc.id}", entity_type="document", entity_id=doc.id)
    ctx.audit("access.grant", "document", doc.id, new={"grant": g.id, "to": f"{g.grantee_type}:{g.grantee_id}", "actions": g.actions,
                                                       "expires_at": iso(exp)}, reason=body.reason)
    ctx.commit()
    return row(g)


class RevokeIn(BaseModel):
    reason: str = Field(min_length=3)


@router.post("/{doc_id}/grants/{gid}/revoke")
def revoke_grant(doc_id: str, gid: str, body: RevokeIn, ctx: Ctx = Depends(get_ctx)):
    doc = ctx.db.get(Document, doc_id)
    if not doc:
        raise NotFound()
    if not (doc_access.evaluate(ctx, doc, "manage_access").allowed or (ctx.can("access.revoke", doc.department_id) if doc.department_id else ctx.can_any_scope("access.revoke"))):
        ctx.deny("access.revoke", "document", doc_id)
        raise Forbidden()
    g = ctx.db.get(DocumentAccessGrant, gid)
    if not g or g.document_id != doc.id or g.revoked_at:
        raise NotFound()
    g.revoked_at, g.revoked_by, g.revoke_reason = utcnow(), ctx.uid, body.reason
    if g.source == "access_request" and g.source_id:
        ar = ctx.db.get(AccessRequest, g.source_id)
        if ar:
            ar.status = "revoked"
    signals.activity(ctx.db, "document", doc.id, "access_revoked", "سحب صلاحية وصول", ctx.uid, reason=body.reason)
    ctx.audit("access.revoke", "document", doc.id, old={"grant": gid}, reason=body.reason)
    ctx.commit()
    return {"ok": True}


# ---------------------------------------------------------------- archive ---
class ArchiveIn(BaseModel):
    physical_location: str | None = None
    notes: str | None = None


@router.post("/{doc_id}/archive")
def archive(doc_id: str, body: ArchiveIn, ctx: Ctx = Depends(get_ctx)):
    doc = load_doc(ctx, doc_id, "archive")
    rec = doc_svc.archive_document(ctx.db, ctx, doc, body.physical_location, body.notes)
    letter = ctx.db.execute(select(Letter).where(Letter.document_id == doc.id)).scalars().first()
    req_ids = [letter.request_id] if letter and letter.request_id else []
    req_ids += list(ctx.db.execute(select(RequestDocument.request_id).where(RequestDocument.document_id == doc.id,
                                                                           RequestDocument.link_role == "main")).scalars())
    for rid in set(req_ids):
        wf.complete_system_stage(ctx.db, ctx, ctx.db.get(Request, rid), "archive", f"تمت الأرشفة برقم {rec.archive_number}")
    ctx.commit()
    return row(rec)


@router.post("/{doc_id}/cover")
def make_cover(doc_id: str, ctx: Ctx = Depends(get_ctx)):
    doc = load_doc(ctx, doc_id)
    ctx.require("letters.cover.generate")
    letter = ctx.db.execute(select(Letter).where(Letter.document_id == doc.id)).scalars().first()
    c = doc_svc.generate_cover(ctx.db, ctx, doc, letter)
    ctx.commit()
    return {"id": c.id, "cover_no": c.cover_no}


class DisposeIn(BaseModel):
    reason: str = Field(min_length=5)
    approval_ref: str = Field(min_length=2)


@router.post("/{doc_id}/dispose")
def dispose(doc_id: str, body: DisposeIn, ctx: Ctx = Depends(get_ctx)):
    """Disposal is only possible after the retention period, with an approval reference; metadata is kept, content is crypto-shredded."""
    doc = load_doc(ctx, doc_id, "delete")
    require_recent_mfa(ctx)
    if doc.legal_hold:
        raise Conflict("المستند تحت تحفظ قانوني ولا يمكن إتلافه")
    arc = ctx.db.execute(select(ArchiveRecord).where(ArchiveRecord.document_id == doc.id)).scalar_one_or_none()
    from ..models import RetentionPolicy
    pol = ctx.db.get(RetentionPolicy, doc.retention_policy_id) if doc.retention_policy_id else None
    if not arc or not pol or pol.status != "approved" or pol.after_action != "dispose_with_approval":
        raise Conflict("لا تسمح سياسة الاحتفاظ المعتمدة بإتلاف هذا المستند")
    if not arc.retention_until or arc.retention_until > date.today():
        raise Conflict("لم تنتهِ مدة الاحتفاظ بعد")
    for v in ctx.db.execute(select(DocumentVersion).where(DocumentVersion.document_id == doc.id)).scalars():
        fstore.shred(ctx.db.get(StoredFile, v.file_id))
        t = ctx.db.get(DocumentText, v.id)
        if t:
            ctx.db.delete(t)
    doc.status, doc.disposed_at = "disposed", utcnow()
    arc.status = "disposed"
    signals.activity(ctx.db, "document", doc.id, "disposed", "إتلاف المحتوى وفق سياسة الاحتفاظ", ctx.uid, reason=f"{body.reason} ({body.approval_ref})")
    ctx.audit("document.dispose", "document", doc.id, reason=f"{body.reason} | {body.approval_ref}")
    ctx.commit()
    return {"ok": True}


@router.post("/{doc_id}/ocr")
def reprocess_ocr(doc_id: str, ctx: Ctx = Depends(get_ctx)):
    """Re-read the text of the current version (OCR for scanned pages) so it can be found by search."""
    doc = load_doc(ctx, doc_id, "edit_metadata")
    if not doc.current_version_id:
        raise Validation("لا يوجد ملف لهذا المستند")
    if not ocr_svc.available():
        raise Conflict("التعرف الضوئي على النصوص (OCR) غير مفعّل على الخادم بعد — يلزم تثبيت ملفات اللغة العربية")
    v = ctx.db.get(DocumentVersion, doc.current_version_id)
    done = ocr_svc.process_version(ctx.db, v)
    ctx.audit("document.ocr", "document", doc.id, new={"version": v.version_no, "ocr": done})
    ctx.commit()
    t = ctx.db.get(DocumentText, v.id)
    return {"status": ocr_svc.status_for(ctx.db, v.id), "chars": len(t.text) if t else 0}

