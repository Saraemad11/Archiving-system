"""System settings, branding, confidentiality levels, document types, retention, numbering, cover template, health."""
from __future__ import annotations

import shutil
from typing import Any

from fastapi import APIRouter, Depends, File, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from ..config import settings as cfg
from ..core import files as fstore
from ..core.context import Ctx, get_ctx, public_ctx
from ..core.errors import Conflict, NotFound, Validation
from ..core.numbering import DEFAULT_SEQUENCES
from ..models import (AuditLog, BackupRecord, ConfidentialityLevel, CoverTemplate, Document, DocumentCategory,
                      DocumentType, EmailOutbox, NumberingSequence, RetentionPolicy, StoredFile, SystemSetting,
                      User, WebhookDelivery, utcnow)
from .common import iso, row

router = APIRouter(tags=["settings"])

DEFAULTS: dict[str, Any] = {
    "org_name": "التحالف الوطني للعمل الأهلي التنموي",
    "org_name_en": "National Alliance for Civil Development Work",
    "org_short_name": "NACDW",
    "system_name": "منظومة الإدارة المؤسسية والأرشفة الإلكترونية",
    "system_name_en": "Enterprise Management & Secure Archive",
    "demo_mode": True,
    "logo_file_id": None,
    "default_receiving_branch": None,
    "require_delivery_proof_for_closure": True,
    "access_request_escalation_hours": 48,
    "deadline_reminder_hours": 24,
    "max_temporary_access_days": 30,
    "watermark_all_views": False,
    # outgoing letter code = issuer code + sequence, entity code, issue date (as in the previous archive system)
    "outgoing_code_date_format": "YYMMDD",        # YYMMDD | YYYYMMDD
    "outgoing_code_sequence": "per_correspondent",  # per_correspondent | global
    "outgoing_code_separator": "-",
}
EDITABLE = set(DEFAULTS) - {"logo_file_id"}


def get_setting(db, key: str):
    s = db.get(SystemSetting, key)
    return s.value if s is not None else DEFAULTS.get(key)


def public_settings(db) -> dict:
    vals = {k: get_setting(db, k) for k in ("org_name", "org_name_en", "org_short_name", "system_name", "system_name_en", "demo_mode")}
    vals["has_logo"] = bool(get_setting(db, "logo_file_id"))
    vals["mfa_enforce"] = cfg.mfa_enforce
    vals["environment"] = cfg.env
    vals["public_base_url"] = cfg.public_base_url
    return vals


@router.get("/public/branding")
def branding(ctx: Ctx = Depends(public_ctx)):
    return public_settings(ctx.db)


@router.get("/public/logo")
def logo(ctx: Ctx = Depends(public_ctx)):
    fid = get_setting(ctx.db, "logo_file_id")
    sf = ctx.db.get(StoredFile, fid) if fid else None
    if not sf:
        raise NotFound("لم يتم رفع شعار بعد")
    return Response(fstore.read(sf), media_type=sf.mime, headers={"Cache-Control": "public, max-age=300"})


@router.get("/settings")
def list_settings(ctx: Ctx = Depends(get_ctx)):
    ctx.require("settings.view")
    return {k: get_setting(ctx.db, k) for k in DEFAULTS}


class SettingIn(BaseModel):
    value: Any


@router.put("/settings/{key}")
def put_setting(key: str, body: SettingIn, ctx: Ctx = Depends(get_ctx)):
    ctx.require("settings.manage")
    if key not in EDITABLE:
        raise Validation("إعداد غير معروف أو غير قابل للتعديل")
    old = get_setting(ctx.db, key)
    s = ctx.db.get(SystemSetting, key) or SystemSetting(key=key)
    s.value, s.updated_by = body.value, ctx.uid
    ctx.db.merge(s)
    ctx.audit("settings.update", "setting", key, old={"value": old}, new={"value": body.value})
    ctx.commit()
    return {"key": key, "value": body.value}


@router.post("/settings/logo")
async def upload_logo(file: UploadFile = File(...), ctx: Ctx = Depends(get_ctx)):
    ctx.require("settings.manage")
    data = await file.read()
    sf = fstore.intake(ctx.db, file.filename or "logo.png", data, ctx.uid)
    if sf.mime not in ("image/png", "image/jpeg", "image/webp"):
        raise Validation("الشعار يجب أن يكون صورة PNG أو JPG أو WEBP")
    s = ctx.db.get(SystemSetting, "logo_file_id") or SystemSetting(key="logo_file_id")
    s.value, s.updated_by = sf.id, ctx.uid
    ctx.db.merge(s)
    ctx.audit("settings.logo", "setting", "logo_file_id", new={"file": sf.id})
    ctx.commit()
    return {"ok": True}


# ------------------------------------------------------- confidentiality ---
class LevelIn(BaseModel):
    code: str = Field(min_length=2, max_length=32, pattern=r"^[a-z0-9_]+$")
    name_ar: str
    name_en: str
    rank: int = Field(ge=1, le=20)
    color: str = "#64748b"
    metadata_visibility: str = Field(pattern="^(all|department|restricted)$")
    original_access: str = Field(pattern="^(role|department|grant)$")
    watermark: bool = False
    allow_download: bool = True
    allow_print: bool = True
    require_mfa: bool = False
    cover_shows_subject: bool = True
    description: str | None = None
    is_active: bool = True


@router.get("/confidentiality-levels")
def list_levels(ctx: Ctx = Depends(get_ctx)):
    return [row(lv) for lv in ctx.db.execute(select(ConfidentialityLevel).order_by(ConfidentialityLevel.rank)).scalars()]


@router.post("/confidentiality-levels")
def create_level(body: LevelIn, ctx: Ctx = Depends(get_ctx)):
    ctx.require("documents.levels.manage")
    if ctx.db.execute(select(ConfidentialityLevel).where(ConfidentialityLevel.code == body.code)).first():
        raise Conflict("الرمز مستخدم")
    lv = ConfidentialityLevel(**body.model_dump())
    ctx.db.add(lv)
    ctx.db.flush()
    ctx.audit("levels.create", "confidentiality_level", lv.id, new=body.model_dump())
    ctx.commit()
    return row(lv)


@router.put("/confidentiality-levels/{lid}")
def update_level(lid: str, body: LevelIn, ctx: Ctx = Depends(get_ctx)):
    ctx.require("documents.levels.manage")
    lv = ctx.db.get(ConfidentialityLevel, lid)
    if not lv:
        raise NotFound()
    old = row(lv)
    data = body.model_dump()
    if lv.is_system:
        data.pop("code")  # system codes are stable identifiers
    for k, v in data.items():
        setattr(lv, k, v)
    ctx.audit("levels.update", "confidentiality_level", lid, old=old, new=data)
    ctx.commit()
    return row(lv)


# ------------------------------------------------------------ doc types ----
class DocTypeIn(BaseModel):
    code: str = Field(min_length=2, max_length=40, pattern=r"^[a-z0-9_]+$")
    name_ar: str
    name_en: str | None = None
    category_id: str | None = None
    default_confidentiality_id: str | None = None
    retention_policy_id: str | None = None
    fields_schema: list = []
    requires_cover: bool = True
    applies_to: list[str] = ["general"]
    is_active: bool = True


def _validate_schema(fs: list) -> None:
    keys = set()
    for f in fs:
        if not isinstance(f, dict) or not f.get("key") or not f.get("label_ar"):
            raise Validation("كل حقل يحتاج key و label_ar")
        if f.get("type", "text") not in ("text", "number", "date", "select", "textarea", "checkbox"):
            raise Validation(f"نوع الحقل غير مدعوم: {f.get('type')}")
        if f["key"] in keys:
            raise Validation(f"الحقل {f['key']} مكرر")
        keys.add(f["key"])


@router.get("/document-types")
def list_types(ctx: Ctx = Depends(get_ctx)):
    return [row(t) for t in ctx.db.execute(select(DocumentType).order_by(DocumentType.name_ar)).scalars()]


@router.post("/document-types")
def create_type(body: DocTypeIn, ctx: Ctx = Depends(get_ctx)):
    ctx.require("documents.types.manage")
    _validate_schema(body.fields_schema)
    if ctx.db.execute(select(DocumentType).where(DocumentType.code == body.code)).first():
        raise Conflict("الرمز مستخدم")
    t = DocumentType(**body.model_dump())
    ctx.db.add(t)
    ctx.db.flush()
    ctx.audit("document_types.create", "document_type", t.id, new=body.model_dump())
    ctx.commit()
    return row(t)


@router.put("/document-types/{tid}")
def update_type(tid: str, body: DocTypeIn, ctx: Ctx = Depends(get_ctx)):
    ctx.require("documents.types.manage")
    _validate_schema(body.fields_schema)
    t = ctx.db.get(DocumentType, tid)
    if not t:
        raise NotFound()
    old = row(t)
    data = body.model_dump()
    if t.is_system:
        data.pop("code")
    for k, v in data.items():
        setattr(t, k, v)
    ctx.audit("document_types.update", "document_type", tid, old=old, new=data)
    ctx.commit()
    return row(t)


@router.get("/document-categories")
def list_categories(ctx: Ctx = Depends(get_ctx)):
    return [row(c) for c in ctx.db.execute(select(DocumentCategory).order_by(DocumentCategory.name_ar)).scalars()]


class CategoryIn(BaseModel):
    code: str = Field(pattern=r"^[a-z0-9_]+$")
    name_ar: str
    name_en: str | None = None
    parent_id: str | None = None


@router.post("/document-categories")
def create_category(body: CategoryIn, ctx: Ctx = Depends(get_ctx)):
    ctx.require("documents.types.manage")
    c = DocumentCategory(**body.model_dump())
    ctx.db.add(c)
    ctx.db.flush()
    ctx.audit("document_categories.create", "document_category", c.id, new=body.model_dump())
    ctx.commit()
    return row(c)


# ------------------------------------------------------------ retention ----
class RetentionIn(BaseModel):
    code: str = Field(pattern=r"^[a-z0-9_]+$")
    name_ar: str
    retain_years: int | None = Field(default=None, ge=0, le=200)
    after_action: str = Field(pattern="^(review|keep_permanently|dispose_with_approval)$")
    description: str | None = None
    status: str = Field(default="pending_approval", pattern="^(pending_approval|approved|retired)$")


@router.get("/retention-policies")
def list_retention(ctx: Ctx = Depends(get_ctx)):
    return [row(r) for r in ctx.db.execute(select(RetentionPolicy).order_by(RetentionPolicy.name_ar)).scalars()]


@router.post("/retention-policies")
def create_retention(body: RetentionIn, ctx: Ctx = Depends(get_ctx)):
    ctx.require("settings.manage")
    r = RetentionPolicy(**body.model_dump())
    ctx.db.add(r)
    ctx.db.flush()
    ctx.audit("retention.create", "retention_policy", r.id, new=body.model_dump())
    ctx.commit()
    return row(r)


@router.put("/retention-policies/{rid}")
def update_retention(rid: str, body: RetentionIn, ctx: Ctx = Depends(get_ctx)):
    ctx.require("settings.manage")
    r = ctx.db.get(RetentionPolicy, rid)
    if not r:
        raise NotFound()
    old = row(r)
    for k, v in body.model_dump().items():
        setattr(r, k, v)
    ctx.audit("retention.update", "retention_policy", rid, old=old, new=body.model_dump())
    ctx.commit()
    return row(r)


# ------------------------------------------------------------ numbering ----
class NumberingIn(BaseModel):
    name_ar: str
    prefix: str = Field(min_length=1, max_length=20, pattern=r"^[A-Za-z0-9\-/]+$")
    pattern: str = Field(min_length=6, max_length=80)
    padding: int = Field(ge=1, le=10)
    reset_yearly: bool = True
    status: str = Field(default="pending_approval", pattern="^(pending_approval|approved)$")


@router.get("/numbering")
def list_numbering(ctx: Ctx = Depends(get_ctx)):
    ctx.require("settings.view")
    tpls = {t.key: t for t in ctx.db.execute(select(NumberingSequence).where(NumberingSequence.is_template.is_(True))).scalars()}
    out = []
    for key, (name, prefix, pattern, pad, reset) in DEFAULT_SEQUENCES.items():
        t = tpls.get(key)
        counters = ctx.db.execute(select(NumberingSequence.period, NumberingSequence.current_value).where(
            NumberingSequence.key == key, NumberingSequence.is_template.is_(False))).all()
        out.append({"key": key, "name_ar": t.name_ar if t else name, "prefix": t.prefix if t else prefix,
                    "pattern": t.pattern if t else pattern, "padding": t.padding if t else pad,
                    "reset_yearly": t.reset_yearly if t else reset, "status": t.status if t else "pending_approval",
                    "counters": [{"period": p, "current": c} for p, c in counters]})
    return out


@router.put("/numbering/{key}")
def update_numbering(key: str, body: NumberingIn, ctx: Ctx = Depends(get_ctx)):
    ctx.require("numbering.manage")
    if key not in DEFAULT_SEQUENCES:
        raise NotFound()
    if "{seq}" not in body.pattern:
        raise Validation("النمط يجب أن يحتوي على {seq}")
    try:
        body.pattern.format(prefix="P", year=2026, dept="D", seq="1")
    except (KeyError, IndexError, ValueError):
        raise Validation("النمط يحتوي على رموز غير مدعومة؛ المسموح: {prefix} {year} {dept} {seq}")
    t = ctx.db.execute(select(NumberingSequence).where(NumberingSequence.key == key, NumberingSequence.is_template.is_(True))).scalar_one_or_none()
    if t is None:
        t = NumberingSequence(key=key, is_template=True, period="template", name_ar=body.name_ar, prefix=body.prefix)
        ctx.db.add(t)
    old = {"prefix": t.prefix, "pattern": t.pattern, "padding": t.padding, "reset_yearly": t.reset_yearly}
    for k, v in body.model_dump().items():
        setattr(t, k, v)
    # counters keep running; changing the prefix/pattern never reuses an issued number because number columns are UNIQUE
    ctx.audit("numbering.update", "numbering", key, old=old, new=body.model_dump())
    ctx.commit()
    return {"ok": True}


# --------------------------------------------------------- cover template --
@router.get("/cover-template")
def get_cover_template(ctx: Ctx = Depends(get_ctx)):
    t = ctx.db.execute(select(CoverTemplate).where(CoverTemplate.is_default.is_(True))).scalars().first()
    return row(t) if t else None


class CoverTplIn(BaseModel):
    name: str = "القالب الافتراضي"
    config: dict


@router.put("/cover-template")
def put_cover_template(body: CoverTplIn, ctx: Ctx = Depends(get_ctx)):
    ctx.require("settings.manage")
    t = ctx.db.execute(select(CoverTemplate).where(CoverTemplate.is_default.is_(True))).scalars().first()
    if not t:
        t = CoverTemplate(is_default=True, name=body.name, config={})
        ctx.db.add(t)
    old = dict(t.config or {})
    t.name, t.config, t.updated_by = body.name, body.config, ctx.uid
    ctx.audit("cover_template.update", "cover_template", t.id, old=old, new=body.config)
    ctx.commit()
    return row(t)


# ---------------------------------------------------------------- health ---
@router.get("/system/health")
def health(ctx: Ctx = Depends(get_ctx)):
    ctx.require("system.health")
    db = ctx.db
    from ..services import scheduler
    try:
        db.execute(select(func.count()).select_from(User)).scalar()
        db_ok = True
    except Exception:  # pragma: no cover
        db_ok = False
    probe = cfg.storage_dir / ".probe"
    try:
        probe.write_text("ok")
        probe.unlink()
        storage_ok = True
    except OSError:
        storage_ok = False
    du = shutil.disk_usage(cfg.storage_dir)
    last_backup = db.execute(select(BackupRecord).order_by(BackupRecord.created_at.desc()).limit(1)).scalar_one_or_none()
    return {
        "database": {"ok": db_ok, "engine": "sqlite" if cfg.database_url.startswith("sqlite") else "postgresql"},
        "storage": {"ok": storage_ok, "free_gb": round(du.free / 1e9, 2), "total_gb": round(du.total / 1e9, 2),
                    "files": db.execute(select(func.count()).select_from(StoredFile)).scalar(),
                    "documents": db.execute(select(func.count()).select_from(Document)).scalar()},
        "scheduler": scheduler.status(),
        "email": {"configured": bool(cfg.smtp_host),
                  "queued": db.execute(select(func.count()).select_from(EmailOutbox).where(EmailOutbox.status == "queued")).scalar(),
                  "not_configured": db.execute(select(func.count()).select_from(EmailOutbox).where(EmailOutbox.status == "not_configured")).scalar()},
        "malware_scanner": {"clamav_configured": bool(cfg.clamav_host), "builtin_checks": True},
        "ocr": {"configured": False, "pdf_text_extraction": True},
        "webhooks": {"pending": db.execute(select(func.count()).select_from(WebhookDelivery).where(WebhookDelivery.status == "pending")).scalar(),
                     "failed": db.execute(select(func.count()).select_from(WebhookDelivery).where(WebhookDelivery.status.in_(("failed", "dead")))).scalar()},
        "audit": {"entries": db.execute(select(func.count()).select_from(AuditLog)).scalar()},
        "backup": row(last_backup) if last_backup else None,
        "security": {"mfa_enforced": cfg.mfa_enforce, "secure_cookies": cfg.secure_cookies, "environment": cfg.env},
        "time": iso(utcnow()),
    }
