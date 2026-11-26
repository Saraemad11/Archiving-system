"""Scheduled reports job.

When a ReportSchedule is due, the report is computed with the *owner's* current
permissions (so a schedule never reveals more than the owner may see today) and an
in-app notification linking to the report is created. Nothing is e-mailed from here.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from urllib.parse import urlencode

from sqlalchemy import or_, select

from ..core import audit as audit_mod
from ..core import signals
from ..core.context import Ctx, load_user_context
from ..db import SessionLocal
from ..models import ReportSchedule, User, utcnow
from .scheduler import job

FREQUENCIES = {"daily": 1, "weekly": 7, "monthly": 30}


def next_run(frequency: str, after: datetime) -> datetime:
    return after + timedelta(days=FREQUENCIES.get(frequency, 1))


def run_schedule(db, s: ReportSchedule, now: datetime) -> dict:
    """Run one schedule inside the caller's transaction. Returns a small result dict."""
    from ..api import reports as rep
    owner = db.get(User, s.owner_user_id)
    if not owner or owner.status != "active":
        s.is_active = False
        return {"status": "deactivated", "reason": "owner_inactive"}
    ctx = load_user_context(Ctx(db=db, user=owner))
    days = FREQUENCIES.get(s.frequency, 1)
    filters = s.filters or {}
    f = rep.ReportFilters(date_from=(now - timedelta(days=days)).date(), date_to=now.date(),
                          department_id=filters.get("department_id"), type=filters.get("type"))
    reason = rep.check_access(ctx, s.report_key, f)
    if reason is None and not ctx.can_any_scope("reports.generate"):
        reason = "لا تملك صلاحية جدولة التقارير"
    if reason:
        s.is_active = False
        signals.notify(db, [owner.id], "report.scheduled", "تم إيقاف تقرير مجدول",
                       f"تم إيقاف جدولة التقرير لأن: {reason}", link="/reports", entity_type="report_schedule",
                       entity_id=s.id)
        return {"status": "deactivated", "reason": reason}
    data = rep.build(ctx, s.report_key, f)
    lines = []
    for k, v in list(data["summary"].items())[:4]:
        lines.append(f"{data['summary_labels'].get(k, k)}: {v if v is not None else '—'}")
    query = {k: v for k, v in f.as_dict().items()}
    link = f"/reports/{s.report_key}?{urlencode(query)}"
    signals.notify(db, [owner.id], "report.scheduled", f"تقرير مجدول جاهز: {data['title']}",
                   "\n".join(lines + ["يمكنك عرض التقرير كاملًا وتصديره من مركز التقارير."]),
                   link=link, entity_type="report_schedule", entity_id=s.id)
    s.last_run_at = now
    s.next_run_at = next_run(s.frequency, now)
    return {"status": "notified", "link": link, "period": f.as_dict()}


@job("scheduled_reports")
def scheduled_reports() -> dict:
    db = SessionLocal()
    entries = []
    try:
        now = utcnow()
        due = db.execute(select(ReportSchedule).where(
            ReportSchedule.is_active.is_(True),
            or_(ReportSchedule.next_run_at.is_(None), ReportSchedule.next_run_at <= now))).scalars().all()
        done = 0
        for s in due:
            try:
                res = run_schedule(db, s, now)
            except Exception as e:  # one broken schedule must not block the others
                db.rollback()
                res = {"status": "error", "error": f"{type(e).__name__}: {e}"[:300]}
                s = db.get(ReportSchedule, s.id)
                if s is not None:
                    s.next_run_at = next_run(s.frequency, now)
            entries.append({"action": "report.scheduled_run", "actor_label": "scheduler", "target_type": "report_schedule",
                            "target_id": s.id if s is not None else None, "new": res,
                            "result": "failure" if res.get("status") == "error" else "success"})
            done += 1
            db.commit()
        if entries:
            audit_mod.write(entries)
        return {"processed": done}
    finally:
        db.close()
