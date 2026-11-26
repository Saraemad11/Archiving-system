"""Encrypted backups (SQLite deployments) and their verification / restore.

Format of a backup file ``backup_dir/eims-YYYYmmdd-HHMMSS.bak``::

    b"EIMSBAK1" | key_id_len (1 byte) | key_id | nonce (12 bytes) | AES-256-GCM(tar.gz)

The tar.gz holds ``eims.db`` (a consistent snapshot taken with the SQLite online
backup API while the application keeps running), the encrypted file store
``storage/`` and ``manifest.json``. The AES key is derived from the master key
(HKDF, info=b"backup"), so restoring requires the same master key(s): back up the
master key separately in a secret manager — it is never written into a backup.

Retention keeps the newest ``EIMS_BACKUP_KEEP`` backups. ``daily_backup`` runs once
per UTC day when ``EIMS_BACKUP_DAILY`` is true.

CLI (python -m app.cli ...):
    backup                         create a backup now
    verify-backup [file|id|latest] decrypt into a temp dir, PRAGMA integrity_check, count tables
    restore <file|id> --yes        replace DB + storage (a safety backup is taken first; stop the app before)

PostgreSQL deployments: this module does not dump PostgreSQL. Use the native tools
instead, e.g. ``pg_dump -Fc -f eims-$(date +%F).dump "$EIMS_DATABASE_URL"`` and
``pg_restore --clean --if-exists -d "$EIMS_DATABASE_URL" eims-YYYY-MM-DD.dump``,
and copy the encrypted ``instance/storage`` directory alongside each dump.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import shutil
import sqlite3
import tarfile
import tempfile
from datetime import datetime
from pathlib import Path

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from sqlalchemy import select

from ..config import settings
from ..core import audit as audit_mod
from ..core.crypto import _derive
from ..db import SessionLocal, engine, is_sqlite
from ..models import BackupRecord, utcnow
from .scheduler import job

MAGIC = b"EIMSBAK1"
PG_MESSAGE = ("النسخ الاحتياطي المدمج يدعم SQLite فقط. مع PostgreSQL استخدم الأدوات الأصلية: "
              "pg_dump -Fc -f eims.dump \"$EIMS_DATABASE_URL\" للنسخ و pg_restore --clean --if-exists -d \"$EIMS_DATABASE_URL\" eims.dump "
              "للاستعادة، مع نسخ مجلد التخزين المشفّر instance/storage بجانب كل نسخة.")
LIVE_STATUSES = ("completed", "verified", "verify_failed")


class BackupError(Exception):
    pass


def sqlite_path() -> Path:
    url = settings.database_url
    if not url.startswith("sqlite"):
        raise BackupError(PG_MESSAGE)
    return Path(url.split("///", 1)[1])


def _key(kid: str) -> bytes:
    return _derive(b"backup", kid)


def _sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _encrypt(data: bytes) -> bytes:
    kid = settings.active_key_id.encode()
    nonce = os.urandom(12)
    header = MAGIC + bytes([len(kid)]) + kid
    return header + nonce + AESGCM(_key(kid.decode())).encrypt(nonce, data, header)


def _decrypt(blob: bytes) -> bytes:
    if not blob.startswith(MAGIC):
        raise BackupError("الملف ليس نسخة احتياطية صالحة")
    n = blob[len(MAGIC)]
    kid = blob[len(MAGIC) + 1: len(MAGIC) + 1 + n]
    header = blob[: len(MAGIC) + 1 + n]
    rest = blob[len(header):]
    try:
        return AESGCM(_key(kid.decode())).decrypt(rest[:12], rest[12:], header)
    except KeyError:
        raise BackupError(f"مفتاح التشفير {kid.decode()} غير متاح")
    except Exception:
        raise BackupError("فشل فك التشفير: الملف تالف أو مفتاح التشفير مختلف")


def _snapshot_db(dest: Path) -> None:
    src = sqlite3.connect(str(sqlite_path()))
    dst = sqlite3.connect(str(dest))
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()


def _db_stats(db_file: Path) -> dict:
    con = sqlite3.connect(str(db_file))
    try:
        integrity = con.execute("PRAGMA integrity_check").fetchone()[0]
        tables = [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
        counts = {}
        for t in ("users", "documents", "letters", "requests", "tasks", "audit_logs", "stored_files"):
            if t in tables:
                counts[t] = con.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0]
        return {"integrity": integrity, "tables": len(tables), "rows": counts}
    finally:
        con.close()


def _target_name(now: datetime) -> Path:
    base = settings.backup_dir / f"eims-{now:%Y%m%d-%H%M%S}.bak"
    p, i = base, 1
    while p.exists():
        p = base.with_name(f"{base.stem}-{i}.bak")
        i += 1
    return p


def create_backup(started_by: str | None = None, note: str | None = None, retention: bool = True) -> BackupRecord:
    """Create an encrypted backup and record it. Raises BackupError on PostgreSQL."""
    sqlite_path()  # raises for PostgreSQL
    now = utcnow()
    target = _target_name(now)
    tmp = Path(tempfile.mkdtemp(prefix="eims-bak-"))
    db = SessionLocal()
    try:
        snap = tmp / "eims.db"
        _snapshot_db(snap)
        stats = _db_stats(snap)
        files = [p for p in settings.storage_dir.rglob("*") if p.is_file() and p.name != ".probe"]
        manifest = {"format": "EIMSBAK1", "created_at": now.isoformat() + "Z", "engine": "sqlite",
                    "db_sha256": _sha256_file(snap), "db_tables": stats["tables"], "db_rows": stats["rows"],
                    "storage_files": len(files), "storage_bytes": sum(p.stat().st_size for p in files),
                    "key_id": settings.active_key_id, "note": note}
        tar_path = tmp / "payload.tar.gz"
        with tarfile.open(tar_path, "w:gz") as tar:
            tar.add(snap, arcname="eims.db")
            for p in files:
                tar.add(p, arcname="storage/" + p.relative_to(settings.storage_dir).as_posix())
            mbytes = json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8")
            info = tarfile.TarInfo("manifest.json")
            info.size = len(mbytes)
            info.mtime = int(now.timestamp())
            tar.addfile(info, io.BytesIO(mbytes))
        blob = _encrypt(tar_path.read_bytes())
        part = target.with_suffix(".part")
        part.write_bytes(blob)
        os.replace(part, target)
        rec = BackupRecord(file_name=target.name, size=target.stat().st_size, sha256=_sha256_file(target), kind="full",
                           status="completed", started_by=started_by,
                           detail=json.dumps({k: manifest[k] for k in ("db_tables", "db_rows", "storage_files",
                                                                        "storage_bytes", "key_id", "note")},
                                             ensure_ascii=False))
        db.add(rec)
        db.commit()
        if retention:
            apply_retention(db)
        return rec
    except BackupError:
        raise
    except Exception as e:
        db.rollback()
        rec = BackupRecord(file_name=target.name, size=0, kind="full", status="failed", started_by=started_by,
                           detail=f"{type(e).__name__}: {e}"[:2000])
        db.add(rec)
        db.commit()
        raise BackupError(f"فشل إنشاء النسخة الاحتياطية: {type(e).__name__}") from e
    finally:
        db.close()
        shutil.rmtree(tmp, ignore_errors=True)


def apply_retention(db) -> list[str]:
    keep = max(1, int(settings.backup_keep or 1))
    rows = db.execute(select(BackupRecord).where(BackupRecord.status.in_(LIVE_STATUSES))
                      .order_by(BackupRecord.created_at.desc(), BackupRecord.file_name.desc())).scalars().all()
    removed = []
    for rec in rows[keep:]:
        p = settings.backup_dir / rec.file_name
        try:
            if p.exists():
                p.unlink()
        except OSError:
            continue
        rec.status = "deleted"
        rec.detail = ((rec.detail or "") + " | removed by retention policy")[:2000]
        removed.append(rec.file_name)
    db.commit()
    return removed


def _safe_extract(tar: tarfile.TarFile, dest: Path) -> None:
    root = dest.resolve()
    for m in tar.getmembers():
        target = (dest / m.name).resolve()
        if not (m.isfile() or m.isdir()) or (root not in target.parents and target != root):
            raise BackupError(f"عنصر غير آمن داخل النسخة: {m.name}")
    if hasattr(tarfile, "data_filter"):
        tar.extractall(dest, filter="data")
    else:  # members were validated above
        tar.extractall(dest)


def _resolve(ref: str | None, db) -> tuple[Path, BackupRecord | None]:
    if not ref or ref == "latest":
        rec = db.execute(select(BackupRecord).where(BackupRecord.status.in_(LIVE_STATUSES))
                         .order_by(BackupRecord.created_at.desc())).scalars().first()
        if not rec:
            raise BackupError("لا توجد نسخ احتياطية")
        return settings.backup_dir / rec.file_name, rec
    rec = db.get(BackupRecord, ref)
    if rec is None:
        rec = db.execute(select(BackupRecord).where(BackupRecord.file_name == Path(ref).name)).scalars().first()
    p = settings.backup_dir / rec.file_name if rec else Path(ref)
    if not p.exists():
        raise BackupError("ملف النسخة الاحتياطية غير موجود")
    return p, rec


def _unpack(path: Path, dest: Path, expected_sha: str | None) -> dict:
    if expected_sha and _sha256_file(path) != expected_sha:
        raise BackupError("بصمة الملف لا تطابق السجل (تم تعديل الملف أو تلفه)")
    data = _decrypt(path.read_bytes())
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tar:
        _safe_extract(tar, dest)
    mf = dest / "manifest.json"
    return json.loads(mf.read_text(encoding="utf-8")) if mf.exists() else {}


def verify_backup(ref: str | None = None) -> dict:
    db = SessionLocal()
    tmp = Path(tempfile.mkdtemp(prefix="eims-verify-"))
    try:
        path, rec = _resolve(ref, db)
        result: dict = {"file": path.name, "record_id": rec.id if rec else None}
        try:
            manifest = _unpack(path, tmp, rec.sha256 if rec else None)
            snap = tmp / "eims.db"
            if not snap.exists():
                raise BackupError("النسخة لا تحتوي على قاعدة البيانات")
            stats = _db_stats(snap)
            storage = [p for p in (tmp / "storage").rglob("*") if p.is_file()] if (tmp / "storage").exists() else []
            ok = stats["integrity"] == "ok" and stats["tables"] > 0 and (
                not manifest or (manifest.get("db_sha256") == _sha256_file(snap)
                                 and manifest.get("storage_files", len(storage)) == len(storage)))
            result.update({"ok": ok, "integrity": stats["integrity"], "tables": stats["tables"], "rows": stats["rows"],
                           "storage_files": len(storage), "manifest": manifest})
        except BackupError as e:
            result.update({"ok": False, "error": str(e)})
        if rec is not None:
            rec.status = "verified" if result["ok"] else "verify_failed"
            rec.verified_at = utcnow()
            rec.detail = json.dumps({k: result.get(k) for k in ("ok", "integrity", "tables", "rows", "storage_files", "error")},
                                    ensure_ascii=False)[:2000]
            db.commit()
            result["status"] = rec.status
            result["verified_at"] = rec.verified_at.isoformat(timespec="seconds") + "Z"
        return result
    finally:
        db.close()
        shutil.rmtree(tmp, ignore_errors=True)


def restore_backup(ref: str) -> dict:
    """Replace the live database and storage with a backup (CLI only; stop the application first)."""
    live_db = sqlite_path()
    tmp = Path(tempfile.mkdtemp(prefix="eims-restore-"))
    try:
        db = SessionLocal()
        try:
            path, rec = _resolve(ref, db)
            rec_id = rec.id if rec else None
            _unpack(path, tmp, rec.sha256 if rec else None)
        finally:
            db.close()
        snap = tmp / "eims.db"
        stats = _db_stats(snap) if snap.exists() else {"integrity": "missing"}
        if stats.get("integrity") != "ok":
            raise BackupError("فشل فحص سلامة قاعدة البيانات داخل النسخة؛ أُلغيت الاستعادة")
        # safety copy of the current state (retention is skipped so no existing backup is removed now)
        safety = create_backup(started_by=None, note=f"safety backup before restoring {path.name}", retention=False)
        # backup history known now (incl. the safety copy) is carried over into the restored database
        db = SessionLocal()
        try:
            history = [{c.key: getattr(r, c.key) for c in BackupRecord.__table__.columns}
                       for r in db.execute(select(BackupRecord)).scalars()]
        finally:
            db.close()
        engine.dispose()
        src, dst = sqlite3.connect(str(snap)), sqlite3.connect(str(live_db))
        try:
            src.backup(dst)
        finally:
            dst.close()
            src.close()
        stamp = utcnow().strftime("%Y%m%d-%H%M%S")
        old_storage = settings.storage_dir.with_name(f"storage.pre-restore-{stamp}")
        if settings.storage_dir.exists():
            os.replace(settings.storage_dir, old_storage)
        if (tmp / "storage").exists():
            shutil.copytree(tmp / "storage", settings.storage_dir)
        else:
            settings.storage_dir.mkdir(parents=True, exist_ok=True)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    # the restored database predates later backups (and the safety copy): re-register them
    db = SessionLocal()
    try:
        known = set(db.execute(select(BackupRecord.id)).scalars())
        for row in history:
            if row["id"] not in known:
                db.add(BackupRecord(**row))
        db.commit()
    finally:
        db.close()
    audit_mod.write([{"action": "backup.restore", "actor_label": "cli", "target_type": "backup",
                      "target_id": rec_id or path.name,
                      "new": {"file": path.name, "safety_backup": safety.file_name,
                              "previous_storage": old_storage.name}}])
    return {"restored": path.name, "safety_backup": safety.file_name, "previous_storage_dir": str(old_storage)}


def record_dict(rec: BackupRecord) -> dict:
    detail = rec.detail
    try:
        detail = json.loads(rec.detail) if rec.detail and rec.detail.startswith("{") else rec.detail
    except ValueError:
        pass
    return {"id": rec.id, "file_name": rec.file_name, "size": rec.size, "sha256": rec.sha256, "kind": rec.kind,
            "status": rec.status, "started_by": rec.started_by, "detail": detail,
            "verified_at": rec.verified_at.isoformat(timespec="seconds") + "Z" if rec.verified_at else None,
            "created_at": rec.created_at.isoformat(timespec="seconds") + "Z" if rec.created_at else None}


# ------------------------------------------------------------------- CLI ---
def cli_backup(argv: list[str]) -> str:
    if not is_sqlite():
        return PG_MESSAGE
    try:
        rec = create_backup(started_by=None, note="cli")
    except BackupError as e:
        return f"backup failed: {e}"
    audit_mod.write([{"action": "backup.create", "actor_label": "cli", "target_type": "backup", "target_id": rec.id,
                      "new": {"file": rec.file_name, "size": rec.size}}])
    return f"backup created: {settings.backup_dir / rec.file_name} ({rec.size} bytes, sha256 {rec.sha256})"


def cli_verify_backup(argv: list[str]) -> str:
    if not is_sqlite():
        return PG_MESSAGE
    ref = argv[0] if argv else "latest"
    try:
        res = verify_backup(ref)
    except BackupError as e:
        return f"verify failed: {e}"
    audit_mod.write([{"action": "backup.verify", "actor_label": "cli", "target_type": "backup",
                      "target_id": res.get("record_id") or res.get("file"), "result": "success" if res.get("ok") else "failure",
                      "new": {k: res.get(k) for k in ("ok", "integrity", "tables", "storage_files")}}])
    return json.dumps({k: v for k, v in res.items() if k != "manifest"}, ensure_ascii=False, indent=2)


def cli_restore(argv: list[str]) -> str:
    if not is_sqlite():
        return PG_MESSAGE
    args = [a for a in argv if not a.startswith("--")]
    if "--yes" not in argv or not args:
        return ("usage: python -m app.cli restore <backup-file|record-id> --yes\n"
                "Stop the application first. The current database and storage are saved in a safety backup, "
                "then replaced by the selected backup. The same master key(s) must be configured.")
    try:
        res = restore_backup(args[0])
    except BackupError as e:
        return f"restore aborted: {e}"
    return json.dumps(res, ensure_ascii=False, indent=2)


# ------------------------------------------------------------------- job ---
@job("daily_backup")
def daily_backup() -> dict:
    if not settings.backup_daily:
        return {"skipped": "disabled"}
    if not is_sqlite():
        return {"skipped": "postgresql: use pg_dump"}
    db = SessionLocal()
    try:
        last = db.execute(select(BackupRecord).where(BackupRecord.started_by.is_(None),
                                                     BackupRecord.status.in_(LIVE_STATUSES + ("deleted",)))
                          .order_by(BackupRecord.created_at.desc())).scalars().first()
        if last and last.created_at.date() == utcnow().date():
            return {"skipped": "already_done_today"}
    finally:
        db.close()
    try:
        rec = create_backup(started_by=None, note="daily")
    except BackupError as e:
        audit_mod.write([{"action": "backup.create", "actor_label": "scheduler", "target_type": "backup",
                          "result": "failure", "reason": str(e)}])
        return {"error": str(e)}
    audit_mod.write([{"action": "backup.create", "actor_label": "scheduler", "target_type": "backup", "target_id": rec.id,
                      "new": {"file": rec.file_name, "size": rec.size}}])
    return {"created": rec.file_name}
