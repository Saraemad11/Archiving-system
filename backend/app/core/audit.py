"""Tamper-evident security audit log.

Rows are written in their own transaction (so denied attempts are recorded even
when the business transaction rolls back), serialised by a lock, and chained:
hash = HMAC(audit_key, prev_hash || canonical_json(row)). Any edit or deletion
breaks verification. UPDATE/DELETE are also blocked by database triggers.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import threading
from datetime import datetime

from sqlalchemy import select, text

from ..db import SessionLocal, engine, is_sqlite
from ..models import AuditLog, SecurityEvent, new_id, utcnow
from .crypto import audit_key

_lock = threading.Lock()
GENESIS = "0" * 64


def _canon(row: dict) -> bytes:
    return json.dumps(row, sort_keys=True, ensure_ascii=False, default=str, separators=(",", ":")).encode("utf-8")


def _row_payload(e: AuditLog) -> dict:
    return {
        "id": e.id, "actor": e.actor_user_id, "label": e.actor_label, "action": e.action,
        "target_type": e.target_type, "target_id": e.target_id, "result": e.result, "ip": e.ip,
        "session": e.session_id, "old": e.old_values, "new": e.new_values, "reason": e.reason,
        "at": e.created_at.isoformat(timespec="microseconds") if isinstance(e.created_at, datetime) else str(e.created_at),
    }


def compute_hash(prev_hash: str, e: AuditLog) -> str:
    return hmac.new(audit_key(), prev_hash.encode() + _canon(_row_payload(e)), hashlib.sha256).hexdigest()


def write(entries: list[dict]) -> None:
    if not entries:
        return
    with _lock:
        db = SessionLocal()
        try:
            if not is_sqlite():
                db.execute(text("SELECT pg_advisory_xact_lock(4242)"))
            last = db.execute(select(AuditLog.hash).order_by(AuditLog.seq.desc()).limit(1)).scalar()
            prev = last or GENESIS
            for en in entries:
                e = AuditLog(
                    id=new_id(), actor_user_id=en.get("actor_user_id"), actor_label=en.get("actor_label"),
                    action=en["action"], target_type=en.get("target_type"),
                    target_id=str(en["target_id"]) if en.get("target_id") is not None else None,
                    result=en.get("result", "success"), ip=en.get("ip"), user_agent=(en.get("user_agent") or "")[:300] or None,
                    session_id=en.get("session_id"), old_values=en.get("old"), new_values=en.get("new"),
                    reason=en.get("reason"), created_at=en.get("at") or utcnow(),
                )
                e.prev_hash = prev
                e.hash = compute_hash(prev, e)
                prev = e.hash
                db.add(e)
            db.commit()
        finally:
            db.close()


def verify_chain(limit: int | None = None) -> dict:
    db = SessionLocal()
    try:
        prev = GENESIS
        count = 0
        q = select(AuditLog).order_by(AuditLog.seq.asc())
        for e in db.execute(q).scalars():
            count += 1
            if e.prev_hash != prev or compute_hash(prev, e) != e.hash:
                return {"valid": False, "checked": count, "broken_at_seq": e.seq, "broken_id": e.id}
            prev = e.hash
            if limit and count >= limit:
                break
        return {"valid": True, "checked": count, "head": prev}
    finally:
        db.close()


def security_event(event_type: str, severity: str = "medium", user_id: str | None = None, ip: str | None = None, **details) -> None:
    db = SessionLocal()
    try:
        db.add(SecurityEvent(event_type=event_type, severity=severity, user_id=user_id, ip=ip, details=details))
        db.commit()
    finally:
        db.close()


def install_append_only_triggers() -> None:
    """Block UPDATE/DELETE on audit_logs at the database level."""
    with engine.begin() as conn:
        if is_sqlite():
            conn.execute(text("""CREATE TRIGGER IF NOT EXISTS audit_logs_no_update BEFORE UPDATE ON audit_logs
                BEGIN SELECT RAISE(ABORT, 'audit_logs is append-only'); END;"""))
            conn.execute(text("""CREATE TRIGGER IF NOT EXISTS audit_logs_no_delete BEFORE DELETE ON audit_logs
                BEGIN SELECT RAISE(ABORT, 'audit_logs is append-only'); END;"""))
        else:
            conn.execute(text("""CREATE OR REPLACE FUNCTION audit_logs_block() RETURNS trigger AS $$
                BEGIN RAISE EXCEPTION 'audit_logs is append-only'; END; $$ LANGUAGE plpgsql;"""))
            conn.execute(text("DROP TRIGGER IF EXISTS audit_logs_block_trg ON audit_logs"))
            conn.execute(text("""CREATE TRIGGER audit_logs_block_trg BEFORE UPDATE OR DELETE ON audit_logs
                FOR EACH ROW EXECUTE FUNCTION audit_logs_block();"""))
