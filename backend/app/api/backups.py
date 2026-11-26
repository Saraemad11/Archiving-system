"""Backups: list, create now, verify (backup.manage). Restore is CLI-only by design."""
from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy import select

from ..config import settings
from ..core.context import Ctx, get_ctx
from ..core.errors import AppError, NotFound
from ..db import is_sqlite
from ..models import BackupRecord
from ..services import backup as svc
from .common import Page

router = APIRouter(prefix="/backups", tags=["backups"])


def _manager(ctx: Ctx) -> None:
    ctx.require("backup.manage")


@router.get("")
def list_backups(ctx: Ctx = Depends(get_ctx), page: Page = Depends(), status: str | None = None):
    _manager(ctx)
    stmt = select(BackupRecord)
    if status:
        stmt = stmt.where(BackupRecord.status == status)
    rows, total = page.apply(ctx.db, stmt.order_by(BackupRecord.created_at.desc(), BackupRecord.file_name.desc()))
    out = page.wrap([svc.record_dict(r) for (r,) in rows], total)
    out["config"] = {
        "engine": "sqlite" if is_sqlite() else "postgresql", "supported": is_sqlite(),
        "keep": settings.backup_keep, "daily": settings.backup_daily, "directory": str(settings.backup_dir),
        "encryption": "AES-256-GCM (مفتاح مشتق من المفتاح الرئيسي)",
        "restore": "الاستعادة من سطر الأوامر فقط: python -m app.cli restore <file> --yes",
        "note": None if is_sqlite() else svc.PG_MESSAGE,
    }
    return out


@router.post("")
def create_backup(ctx: Ctx = Depends(get_ctx)):
    _manager(ctx)
    if not is_sqlite():
        raise AppError(svc.PG_MESSAGE, "backup_engine_unsupported", 409)
    try:
        rec = svc.create_backup(started_by=ctx.uid, note="manual")
    except svc.BackupError as e:
        ctx.audit("backup.create", "backup", None, result="failure", reason=str(e), immediate=True)
        raise AppError(str(e), "backup_failed", 500)
    ctx.audit("backup.create", "backup", rec.id, new={"file": rec.file_name, "size": rec.size, "sha256": rec.sha256})
    ctx.commit()
    return svc.record_dict(rec)


@router.post("/{bid}/verify")
def verify_backup(bid: str, ctx: Ctx = Depends(get_ctx)):
    _manager(ctx)
    rec = ctx.db.get(BackupRecord, bid)
    if not rec or rec.status in ("deleted", "failed"):
        raise NotFound("النسخة الاحتياطية غير موجودة أو غير متاحة")
    if not is_sqlite():
        raise AppError(svc.PG_MESSAGE, "backup_engine_unsupported", 409)
    try:
        res = svc.verify_backup(rec.id)
    except svc.BackupError as e:
        res = {"ok": False, "error": str(e), "record_id": rec.id}
    ctx.audit("backup.verify", "backup", rec.id, result="success" if res.get("ok") else "failure",
              new={k: res.get(k) for k in ("ok", "integrity", "tables", "storage_files", "error")})
    ctx.commit()
    return res
