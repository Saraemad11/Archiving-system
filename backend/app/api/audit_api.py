"""Audit log viewer, chain verification and security events.

The audit log is append-only (DB triggers block UPDATE/DELETE) and hash-chained,
so this module deliberately exposes no update or delete endpoints for it.
"""
from __future__ import annotations

from datetime import date, timedelta

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select

from ..core import audit as audit_mod
from ..core.context import Ctx, get_ctx
from ..core.errors import Conflict, NotFound, Validation
from ..models import AuditLog, SecurityEvent, utcnow
from .common import Page, iso, like, user_names

router = APIRouter(tags=["audit"])

RESULTS = ("success", "denied", "failure")
EVENT_STATUSES = ("open", "acknowledged", "resolved")
SEVERITIES = ("low", "medium", "high", "critical")


def _entry(e: AuditLog) -> dict:
    return {
        "seq": e.seq, "id": e.id, "actor_user_id": e.actor_user_id, "actor_label": e.actor_label, "action": e.action,
        "target_type": e.target_type, "target_id": e.target_id, "result": e.result, "ip": e.ip,
        "user_agent": e.user_agent, "session_id": e.session_id, "old_values": e.old_values, "new_values": e.new_values,
        "reason": e.reason, "created_at": iso(e.created_at), "prev_hash": e.prev_hash, "hash": e.hash,
    }


@router.get("/audit/logs")
def audit_logs(ctx: Ctx = Depends(get_ctx), page: Page = Depends(), actor: str | None = None,
               action: str | None = None, target_type: str | None = None, target_id: str | None = None,
               result: str | None = None, ip: str | None = None, date_from: date | None = None,
               date_to: date | None = None):
    ctx.require("audit.view")
    stmt = select(AuditLog)
    if actor:
        stmt = stmt.where(or_(AuditLog.actor_user_id == actor.strip(), AuditLog.actor_label.ilike(like(actor))))
    if action:
        a = action.strip()
        # "document.*" -> prefix match; otherwise exact match
        stmt = stmt.where(AuditLog.action.like(a[:-1].replace("%", "") + "%") if a.endswith("*") else AuditLog.action == a)
    if target_type:
        stmt = stmt.where(AuditLog.target_type == target_type)
    if target_id:
        stmt = stmt.where(AuditLog.target_id == target_id)
    if result:
        if result not in RESULTS:
            raise Validation("قيمة النتيجة غير صالحة")
        stmt = stmt.where(AuditLog.result == result)
    if ip:
        stmt = stmt.where(AuditLog.ip == ip)
    if date_from:
        stmt = stmt.where(AuditLog.created_at >= date_from)
    if date_to:
        stmt = stmt.where(AuditLog.created_at < date_to + timedelta(days=1))
    rows, total = page.apply(ctx.db, stmt.order_by(AuditLog.seq.desc()))
    entries = [r[0] for r in rows]
    names = user_names(ctx.db, [e.actor_user_id for e in entries])
    items = []
    for e in entries:
        d = _entry(e)
        d["actor_name"] = names.get(e.actor_user_id)
        items.append(d)
    filters = {k: v for k, v in {"actor": actor, "action": action, "target_type": target_type, "target_id": target_id,
                                 "result": result, "ip": ip, "date_from": iso(date_from), "date_to": iso(date_to)}.items() if v}
    # Reading the audit trail is itself a sensitive action and is recorded.
    ctx.audit("audit.search", "audit_log", None, new={"filters": filters, "page": page.page})
    ctx.commit()
    return page.wrap(items, total)


@router.get("/audit/actions")
def audit_actions(ctx: Ctx = Depends(get_ctx)):
    """Distinct action codes (for filter drop-downs)."""
    ctx.require("audit.view")
    rows = ctx.db.execute(select(AuditLog.action, func.count()).group_by(AuditLog.action).order_by(AuditLog.action)).all()
    return {"items": [{"action": a, "count": n} for a, n in rows]}


@router.get("/audit/verify")
def audit_verify(ctx: Ctx = Depends(get_ctx)):
    ctx.require("audit.verify")
    res = audit_mod.verify_chain()
    if not res.get("valid"):
        audit_mod.security_event("audit_chain_broken", "critical", user_id=ctx.uid, ip=ctx.ip,
                                 broken_at_seq=res.get("broken_at_seq"), broken_id=res.get("broken_id"))
    ctx.audit("audit.verify", "audit_log", None, result="success" if res.get("valid") else "failure",
              new={k: v for k, v in res.items() if k != "head"})
    ctx.commit()
    res["verified_at"] = iso(utcnow())
    return res


# ------------------------------------------------------------ security events
def _event(e: SecurityEvent, names: dict) -> dict:
    return {"id": e.id, "event_type": e.event_type, "severity": e.severity, "user_id": e.user_id,
            "user_name": names.get(e.user_id), "ip": e.ip, "details": e.details, "status": e.status,
            "resolved_by": e.resolved_by, "resolved_by_name": names.get(e.resolved_by), "resolved_at": iso(e.resolved_at),
            "created_at": iso(e.created_at)}


@router.get("/security/events")
def security_events(ctx: Ctx = Depends(get_ctx), page: Page = Depends(), status: str | None = None,
                    severity: str | None = None, event_type: str | None = None, user_id: str | None = None,
                    date_from: date | None = None, date_to: date | None = None):
    ctx.require("security.events")
    stmt = select(SecurityEvent)
    if status:
        if status not in EVENT_STATUSES:
            raise Validation("حالة غير صالحة")
        stmt = stmt.where(SecurityEvent.status == status)
    if severity:
        if severity not in SEVERITIES:
            raise Validation("درجة الخطورة غير صالحة")
        stmt = stmt.where(SecurityEvent.severity == severity)
    if event_type:
        stmt = stmt.where(SecurityEvent.event_type == event_type)
    if user_id:
        stmt = stmt.where(SecurityEvent.user_id == user_id)
    if date_from:
        stmt = stmt.where(SecurityEvent.created_at >= date_from)
    if date_to:
        stmt = stmt.where(SecurityEvent.created_at < date_to + timedelta(days=1))
    rows, total = page.apply(ctx.db, stmt.order_by(SecurityEvent.created_at.desc(), SecurityEvent.id.desc()))
    evs = [r[0] for r in rows]
    names = user_names(ctx.db, [e.user_id for e in evs] + [e.resolved_by for e in evs])
    out = page.wrap([_event(e, names) for e in evs], total)
    counts = ctx.db.execute(select(SecurityEvent.status, func.count()).group_by(SecurityEvent.status)).all()
    out["counts"] = {s: 0 for s in EVENT_STATUSES} | {s: n for s, n in counts}
    return out


class EventActionIn(BaseModel):
    note: str | None = Field(default=None, max_length=2000)


def _load_event(ctx: Ctx, eid: str) -> SecurityEvent:
    ev = ctx.db.get(SecurityEvent, eid)
    if not ev:
        raise NotFound()
    return ev


@router.post("/security/events/{eid}/acknowledge")
def acknowledge_event(eid: str, body: EventActionIn | None = None, ctx: Ctx = Depends(get_ctx)):
    ctx.require("security.events")
    ev = _load_event(ctx, eid)
    if ev.status != "open":
        raise Conflict("لا يمكن الإقرار إلا بالأحداث المفتوحة")
    ev.status = "acknowledged"
    ctx.audit("security_event.acknowledge", "security_event", ev.id, old={"status": "open"},
              new={"status": "acknowledged"}, reason=body.note if body else None)
    ctx.commit()
    return _event(ev, user_names(ctx.db, [ev.user_id, ev.resolved_by]))


@router.post("/security/events/{eid}/resolve")
def resolve_event(eid: str, body: EventActionIn | None = None, ctx: Ctx = Depends(get_ctx)):
    ctx.require("security.events")
    ev = _load_event(ctx, eid)
    if ev.status == "resolved":
        raise Conflict("الحدث مغلق بالفعل")
    old = ev.status
    ev.status, ev.resolved_by, ev.resolved_at = "resolved", ctx.uid, utcnow()
    ctx.audit("security_event.resolve", "security_event", ev.id, old={"status": old}, new={"status": "resolved"},
              reason=body.note if body else None)
    ctx.commit()
    return _event(ev, user_names(ctx.db, [ev.user_id, ev.resolved_by]))
