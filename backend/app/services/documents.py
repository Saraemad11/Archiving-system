"""Document lifecycle: create, version, archive (with completeness checks), cover generation, disposal."""
from __future__ import annotations

from datetime import date

from sqlalchemy import func, select

from ..core import files as fstore
from ..core import signals
from ..core.codes import verify_url
from ..core.context import Ctx
from ..core.crypto import human_ref
from ..core.errors import Conflict, Validation
from ..core.numbering import next_number
from ..models import (AddressedEntity, ArchiveRecord, ConfidentialityLevel, Correspondent, CoverLetter, CoverTemplate,
                      Document, DocumentRelationship, DocumentText,
                      DocumentType, DocumentVersion, Letter, OrgUnit, RetentionPolicy, User, utcnow)

DEFAULT_COVER_CONFIG = {
    "show_logo": True, "show_qr": True, "show_barcode": True, "accent": "#106B62",
    "header_lines": [], "footer_note": "هذا الغلاف للتعريف بالمستند فقط ولا يتضمن محتواه، ولا يمنح حامله أي صلاحية للاطلاع على المستند الأصلي.",
    "fields": ["letter_number", "issuer", "doc_code", "registered_at", "letter_date", "source", "recipient", "department",
               "document_type", "subject", "summary", "confidentiality", "priority", "attachments_count",
               "pages_count", "receipt_method", "receiving_branch", "external_ref", "registered_by", "required_action",
               "admin_notes"],
}


def _unique_verify_ref(db) -> str:
    for _ in range(10):
        ref = human_ref(12)
        if not db.execute(select(Document.id).where(Document.verify_ref == ref)).first():
            return ref
    raise RuntimeError("could not allocate verify reference")


def create_document(db, ctx: Ctx, *, title: str, document_type_id: str, confidentiality_level_id: str | None,
                    department_id: str | None, source: str = "general", owner_user_id: str | None = None,
                    access_manager_user_id: str | None = None, summary: str | None = None, doc_date: date | None = None,
                    metadata: dict | None = None, file: tuple[str, bytes] | None = None,
                    change_description: str | None = None, status: str = "registered") -> Document:
    dt = db.get(DocumentType, document_type_id)
    if not dt or not dt.is_active:
        raise Validation("نوع المستند غير صالح")
    level_id = confidentiality_level_id or dt.default_confidentiality_id
    if not level_id or not db.get(ConfidentialityLevel, level_id):
        raise Validation("حدد درجة السرية")
    if department_id and not db.get(OrgUnit, department_id):
        raise Validation("الإدارة غير موجودة")
    _validate_fields(dt, metadata or {})
    doc = Document(doc_code=next_number(db, "DOC"), verify_ref=_unique_verify_ref(db), title=title.strip()[:500],
                   summary=summary, document_type_id=dt.id, category_id=dt.category_id, confidentiality_level_id=level_id,
                   department_id=department_id, owner_user_id=owner_user_id or ctx.uid,
                   access_manager_user_id=access_manager_user_id or owner_user_id or ctx.uid, source=source,
                   status=status, doc_date=doc_date, metadata_fields=metadata or {},
                   retention_policy_id=dt.retention_policy_id, created_by=ctx.uid)
    db.add(doc)
    db.flush()
    if file:
        add_version(db, ctx, doc, file[0], file[1], change_description or "النسخة الأولى")
    signals.activity(db, "document", doc.id, "created", f"تسجيل المستند {doc.doc_code}", ctx.uid)
    ctx.audit("document.create", "document", doc.id, new={"doc_code": doc.doc_code, "level": level_id, "type": dt.code})
    return doc


def _validate_fields(dt: DocumentType, values: dict) -> None:
    missing = [f.get("label_ar") for f in (dt.fields_schema or []) if f.get("required") and values.get(f["key"]) in (None, "")]
    if missing:
        raise Validation("حقول مطلوبة لهذا النوع من المستندات: " + "، ".join(missing))


def add_version(db, ctx: Ctx, doc: Document, filename: str, data: bytes, change_description: str | None,
                is_draft: bool = True) -> DocumentVersion:
    if doc.is_locked:
        raise Conflict("المستند مثبت بعد الإصدار الرسمي؛ أي تعديل يتطلب إجراء تعديل جديد بصلاحيات مناسبة")
    if doc.status == "disposed":
        raise Conflict("تم إتلاف المستند")
    sf = fstore.intake(db, filename, data, ctx.uid)
    dup = db.execute(select(DocumentVersion.document_id).join(
        fstore.StoredFile, fstore.StoredFile.id == DocumentVersion.file_id).where(
        fstore.StoredFile.sha256 == sf.sha256, DocumentVersion.document_id != doc.id).limit(1)).scalar()
    n = (db.execute(select(func.max(DocumentVersion.version_no)).where(DocumentVersion.document_id == doc.id)).scalar() or 0) + 1
    v = DocumentVersion(document_id=doc.id, version_no=n, file_id=sf.id, uploaded_by=ctx.uid,
                        change_description=change_description, is_draft=is_draft)
    db.add(v)
    db.flush()
    doc.current_version_id = v.id
    if sf.page_count:
        doc.page_count = sf.page_count
    text = fstore.extract_text(sf, data)
    from . import ocr
    partial = ocr.needs_ocr(sf, data)  # scanned pages / images: the background OCR job fills these in
    if text:
        db.add(DocumentText(version_id=v.id, document_id=doc.id, text=text, method="pdf_text_partial" if partial else "pdf_text"))
    signals.activity(db, "document", doc.id, "version_uploaded", f"رفع الإصدار رقم {n}" + (f" — {change_description}" if change_description else ""),
                     ctx.uid, reason=("ملف مطابق موجود في مستند آخر" if dup else None))
    ctx.audit("document.upload_version", "document", doc.id, new={"version": n, "sha256": sf.sha256, "size": sf.size,
                                                                   "scan": sf.scan_status, "duplicate_of": dup})
    v._duplicate_of = dup  # surfaced to the API caller as a warning
    doc._last_duplicate_of = dup  # callers keep a strong reference to doc (the session map is weak)
    return v


def completeness(db, doc: Document) -> list[dict]:
    dt = db.get(DocumentType, doc.document_type_id)
    letter = db.execute(select(Letter).where(Letter.document_id == doc.id)).scalars().first()
    checks = [
        {"key": "has_file", "label": "يوجد ملف أصلي مرفوع", "ok": bool(doc.current_version_id)},
        {"key": "title", "label": "العنوان والنوع ودرجة السرية مستكملة", "ok": bool(doc.title and doc.document_type_id and doc.confidentiality_level_id)},
        {"key": "department", "label": "تحديد الإدارة المالكة", "ok": bool(doc.department_id)},
        {"key": "required_fields", "label": "الحقول الإلزامية لنوع المستند", "ok": all(
            (doc.metadata_fields or {}).get(f["key"]) not in (None, "") for f in (dt.fields_schema or []) if f.get("required"))},
    ]
    if dt and dt.requires_cover:
        has_cover = db.execute(select(CoverLetter.id).where(CoverLetter.document_id == doc.id)).first() is not None
        checks.append({"key": "cover", "label": "إنشاء الغلاف الخارجي", "ok": has_cover})
    if letter and letter.direction == "outgoing":
        checks.append({"key": "issued", "label": "إصدار الخطاب رسميًا (نسخة معتمدة)", "ok": letter.status in ("issued", "dispatched", "delivered", "archived") and bool(doc.official_version_id)})
    return checks


def archive_document(db, ctx: Ctx, doc: Document, physical_location: str | None, notes: str | None) -> ArchiveRecord:
    if db.execute(select(ArchiveRecord.id).where(ArchiveRecord.document_id == doc.id)).first():
        raise Conflict("المستند مؤرشف بالفعل")
    checks = completeness(db, doc)
    missing = [c["label"] for c in checks if not c["ok"]]
    if missing:
        raise Validation("لا يمكن اعتبار المستند مؤرشفًا قبل استكمال: " + "، ".join(missing), {"checks": checks})
    pol = db.get(RetentionPolicy, doc.retention_policy_id) if doc.retention_policy_id else None
    until = None
    if pol and pol.retain_years:
        today = date.today()
        try:
            until = today.replace(year=today.year + pol.retain_years)
        except ValueError:
            until = today.replace(year=today.year + pol.retain_years, day=28)
    rec = ArchiveRecord(archive_number=next_number(db, "ARC"), document_id=doc.id, archived_by=ctx.uid,
                        physical_location=physical_location, retention_policy_id=doc.retention_policy_id,
                        retention_until=until, completeness={c["key"]: c["ok"] for c in checks}, notes=notes)
    db.add(rec)
    doc.status = "archived"
    letter = db.execute(select(Letter).where(Letter.document_id == doc.id)).scalars().first()
    if letter:
        letter.archive_status = "archived"
        letter.status = "archived"
    signals.activity(db, "document", doc.id, "archived", f"أرشفة المستند برقم أرشيف {rec.archive_number}", ctx.uid,
                     request_id=letter.request_id if letter else None)
    signals.notify(db, [doc.owner_user_id], "archive.completed", f"اكتملت أرشفة {doc.doc_code}", doc.title,
                   link=f"/documents/{doc.id}", entity_type="document", entity_id=doc.id, exclude=ctx.uid)
    signals.emit(db, "document.archived", {"document_id": doc.id, "doc_code": doc.doc_code, "archive_number": rec.archive_number})
    ctx.audit("document.archive", "document", doc.id, new={"archive_number": rec.archive_number})
    return rec


def _attachment_info(db, doc: Document) -> tuple[Document | None, Letter | None, int]:
    """(parent document, parent letter) when this document is an attachment; plus how many attachments it has."""
    parent_id = db.execute(select(DocumentRelationship.to_document_id).where(
        DocumentRelationship.from_document_id == doc.id, DocumentRelationship.relation_type == "attachment_of")).scalar()
    parent = db.get(Document, parent_id) if parent_id else None
    parent_letter = db.execute(select(Letter).where(Letter.document_id == parent.id)).scalars().first() if parent else None
    n = db.execute(select(func.count()).select_from(DocumentRelationship).where(
        DocumentRelationship.to_document_id == doc.id, DocumentRelationship.relation_type == "attachment_of")).scalar() or 0
    return parent, parent_letter, int(n)


def _routed_names(db, letter_id: str) -> str | None:
    from ..models import LetterRecipient
    ids = db.execute(select(LetterRecipient.user_id).where(LetterRecipient.letter_id == letter_id, LetterRecipient.role == "to",
                                                           LetterRecipient.forwarded_from_id.is_(None))).scalars().all()
    names = [db.get(User, i).display_name for i in ids if i]
    return "، ".join(names) or None


def cover_snapshot(db, doc: Document, letter: Letter | None, generated_by: User | None) -> dict:
    """What the outer cover shows. The subject and its summary are always printed (whatever the confidentiality);
    the code is the letter's own registry number (e.g. ب99-هـ50-260908), not a random reference."""
    from ..api.settings_api import get_setting
    from .outgoing_code import latin
    lv = db.get(ConfidentialityLevel, doc.confidentiality_level_id)
    dt = db.get(DocumentType, doc.document_type_id)
    unit = db.get(OrgUnit, doc.department_id) if doc.department_id else None
    org_name = get_setting(db, "org_name")
    parent, parent_letter, n_atts = _attachment_info(db, doc)
    is_attachment = parent is not None
    atts_count = max(n_atts, (letter.attachments_count or 0) if letter else 0)
    if is_attachment:
        kind = "مرفق" + (f" — تابع للخطاب {parent_letter.letter_number}" if parent_letter and parent_letter.letter_number
                         else f" — تابع للمستند {parent.doc_code}")
    else:
        kind = "أصل — " + (f"معه {atts_count} مرفق" if atts_count == 1 else f"معه {atts_count} مرفقات" if atts_count else "بدون مرفقات")
    type_name = dt.name_ar if dt else "مستند"
    snap = {
        "org_name": org_name, "org_name_en": get_setting(db, "org_name_en"),
        "doc_code": doc.doc_code, "verify_ref": doc.verify_ref, "verify_url": verify_url(doc.verify_ref),
        "document_type": f"{type_name} ({kind})", "document_type_name": type_name,
        "is_attachment": is_attachment, "attachment_kind": kind,
        "department": unit.name_ar if unit else None,
        "confidentiality": {"name_ar": lv.name_ar, "code": lv.code, "color": lv.color} if lv else None,
        "subject": letter.subject if letter else doc.title,
        "summary": (letter.summary if letter else None) or doc.summary,
        "pages_count": (letter.pages_count if letter and letter.pages_count else doc.page_count),
        "registered_at": (letter.registered_at if letter else doc.created_at).isoformat(timespec="minutes") + "Z",
        "registered_by": generated_by.display_name if generated_by else None,
        "masked": False, "attachments_count": atts_count,
    }
    if letter:
        title = {"incoming": "غلاف خطاب وارد", "outgoing": "غلاف خطاب صادر", "internal": "غلاف خطاب داخلي"}[letter.direction]
        recip_unit = db.get(OrgUnit, letter.recipient_unit_id) if letter.recipient_unit_id else None
        corr = db.get(Correspondent, letter.correspondent_id) if letter.correspondent_id else None
        ent = db.get(AddressedEntity, letter.addressed_entity_id) if letter.addressed_entity_id else None
        number = letter.letter_number
        sealed = letter.direction == "outgoing"
        snap.update({
            "title": title, "direction": letter.direction, "letter_number": number or "يُمنح عند الإصدار",
            "barcode_value": letter.number_latin or (latin(number) if number else None) or doc.doc_code,
            "letter_date": letter.letter_date.isoformat() if letter.letter_date else None,
            "issuer": f"{corr.code} — {corr.name}" + (f" ({corr.title})" if corr.title else "") if corr else None,
            "source": letter.external_entity if letter.direction == "incoming" else (
                f"{org_name} — {corr.name}" if corr else org_name),
            "recipient": (unit.name_ar if unit else org_name) if letter.direction == "incoming" else (
                recip_unit.name_ar if recip_unit else (f"{ent.code} — {ent.name}" if ent else letter.external_entity)),
            "priority": letter.priority,
            "receipt_method": letter.receipt_method or letter.sending_method, "receiving_branch": letter.receiving_branch,
            "external_ref": letter.external_ref_number, "required_action": letter.required_action,
            "subject_type": letter.subject_type,
            "responsible": (db.get(User, letter.responsible_user_id).display_name if letter.responsible_user_id else None),
            "routed_to": _routed_names(db, letter.id),
        })
        if sealed:
            # outgoing: the code (issuer + sequence - entity - date) lives inside, on the letter itself. The outer cover shows
            # no code, no issuer symbol and no entity: only the QR code and the barcode carry it, in "archived" form.
            snap.update({"sealed": True, "letter_number": None, "issuer": None, "source": None, "recipient": None,
                         "qr_value": number or None, "barcode_value": letter.number_latin or (latin(number) if number else doc.doc_code)})
    elif is_attachment and parent_letter and parent_letter.direction == "outgoing":
        snap.update({"title": "غلاف مرفق", "direction": "outgoing", "sealed": True, "letter_number": None, "source": None,
                     "document_type": f"{type_name} (مرفق)", "attachment_kind": "مرفق",
                     "qr_value": parent_letter.letter_number or None,
                     "barcode_value": parent_letter.number_latin or doc.doc_code})
    elif is_attachment:
        pnum = parent_letter.letter_number if parent_letter and parent_letter.letter_number else None
        snap.update({"title": "غلاف مرفق", "direction": parent_letter.direction if parent_letter else None,
                     "letter_number": pnum or doc.doc_code,
                     "barcode_value": (parent_letter.number_latin if parent_letter and parent_letter.number_latin else None) or doc.doc_code,
                     "source": parent_letter.external_entity if parent_letter else None})
    else:
        snap.update({"title": "غلاف مستند", "direction": None, "letter_number": doc.doc_code, "barcode_value": doc.doc_code})
    return snap


def generate_cover(db, ctx: Ctx, doc: Document, letter: Letter | None, admin_notes: str | None = None) -> CoverLetter:
    tpl = db.execute(select(CoverTemplate).where(CoverTemplate.is_default.is_(True))).scalars().first()
    prev = db.execute(select(func.max(CoverLetter.revision)).where(CoverLetter.document_id == doc.id)).scalar() or 0
    snap = cover_snapshot(db, doc, letter, ctx.user)
    snap["admin_notes"] = admin_notes
    c = CoverLetter(cover_no=next_number(db, "COV"), document_id=doc.id, letter_id=letter.id if letter else None,
                    template_id=tpl.id if tpl else None, snapshot=snap, revision=prev + 1, generated_by=ctx.uid)
    db.add(c)
    db.flush()
    signals.activity(db, "document", doc.id, "cover_generated", f"إنشاء الغلاف الخارجي {c.cover_no} (مراجعة {c.revision})", ctx.uid,
                     request_id=letter.request_id if letter else None)
    ctx.audit("cover.generate", "document", doc.id, new={"cover_no": c.cover_no, "revision": c.revision})
    return c
