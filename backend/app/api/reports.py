"""Reports center: chart-ready JSON reports, exports (XLSX / CSV) and scheduled reports.

Every report is scoped by the caller's own permissions:
* documents / letters through doc_access.visible_filter(ctx)
* requests through services.requests.visible_requests_filter(ctx)
* tasks: assigned to / created by the caller, or in units where tasks.view_department applies
* a department-scoped reports.view (or reports.security) further limits the data to those units
HR figures are provided by the HR module and are not part of this center.
"""
from __future__ import annotations

import csv
import io
import json
from dataclasses import asdict, dataclass
from datetime import date, datetime, time, timedelta

from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import extract, false, func, or_, select, true

from ..core.context import Ctx, get_ctx
from ..core.errors import Forbidden, NotFound, Validation
from ..models import (ActivityEvent, AuditLog, ConfidentialityLevel, Document, DocumentAccessGrant, DocumentType,
                      Employee, Letter, ReportSchedule, Request, RequestType, Role, SecurityEvent, Task, TaskAssignee,
                      User, WorkflowInstanceStage, utcnow)
from ..services import doc_access
from ..services.documents import completeness
from ..services.requests import visible_requests_filter
from .common import iso, level_map, unit_names, user_names

router = APIRouter(prefix="/reports", tags=["reports"])

# key -> (title, required permission, description)
REPORTS: dict[str, tuple[str, str, str]] = {
    "letters": ("دفتر الخطابات (الوارد والصادر)", "reports.view",
                "كل الخطابات المسجلة في الفترة المختارة — أسبوع أو شهر أو فترة محددة: الرقم والتاريخ والموضوع والجهة والحالة، مع إمكانية التصدير والطباعة"),
    "archive": ("تقرير الأرشيف والمراسلات", "reports.view",
                "الوارد والصادر شهريًا، المستندات حسب النوع والإدارة ودرجة السرية، حالة الأرشفة، نقص البيانات، آخر نشاط"),
    "workflow": ("تقرير الطلبات ومسارات العمل", "reports.view",
                 "إجمالي الطلبات والمنجز والمعلق والمتأخر، متوسط زمن الإنجاز، متوسط مدة كل مرحلة، الاختناقات، نسبة إعادة العمل"),
    "tasks": ("تقرير المهام", "reports.view", "المهام المنجزة والمعلقة والمتأخرة، عبء العمل لكل موظف ولكل إدارة"),
    "security": ("التقرير الأمني", "reports.security",
                 "محاولات الدخول الفاشلة، رفض الوصول، الاطلاع على المستندات السرية وتنزيلها وطباعتها، تغييرات الأدوار، الصلاحيات المؤقتة"),
}
OPEN_REQ = ("submitted", "in_progress", "pending_closure")
OPEN_TASK = ("pending", "assigned", "in_progress", "under_review", "blocked", "returned")
SENSITIVE_DOC_ACTIONS = ("document.view_original", "document.download", "document.print")
ROLE_CHANGE_PATTERNS = ("%role%", "%permission%")
METADATA_CHECKS = ("title", "department", "required_fields")
FREQUENCIES = {"daily": 1, "weekly": 7, "monthly": 30}

LABELS = {
    "letter_number": "الرقم", "date": "التاريخ", "subject": "الموضوع", "entity": "الجهة", "department": "الإدارة",
    "recipients": "الموجّه إليهم", "issuer": "المُصدِر", "status_ar": "الحالة", "archive_ar": "الأرشفة", "external_ref": "رقم الجهة",
    "period": "الفترة", "incoming": "وارد", "outgoing": "صادر", "internal": "داخلي", "name": "الاسم", "count": "العدد",
    # summary keys
    "documents_total": "إجمالي المستندات", "letters_incoming": "الخطابات الواردة", "letters_outgoing": "الخطابات الصادرة",
    "letters_internal": "الخطابات الداخلية", "archived": "مؤرشف", "pending_archive": "بانتظار الأرشفة",
    "missing_metadata": "مستندات ببيانات تعريفية ناقصة", "incomplete_for_archive": "مستندات غير مستوفية لشروط الأرشفة",
    "confidential_plus": "مستندات سرية فأعلى", "completeness_checked": "عدد المستندات التي تم فحص اكتمالها",
    "total": "الإجمالي", "drafts": "مسودات", "completed": "منجز", "pending": "قيد التنفيذ", "rejected": "مرفوض",
    "cancelled": "ملغى", "overdue": "متأخر", "avg_completion_hours": "متوسط زمن الإنجاز (ساعة)",
    "rework_rate": "نسبة إعادة العمل (%)", "requests_with_rework": "طلبات أعيدت للتعديل",
    "requests_in_workflow": "طلبات دخلت مسار العمل", "active_stages": "مراحل نشطة", "overdue_stages": "مراحل متأخرة",
    "blocked": "متوقفة", "returned": "معادة", "on_time_rate": "نسبة الإنجاز في الموعد (%)",
    "failed_logins": "محاولات دخول فاشلة", "access_denied": "حالات رفض الوصول", "denied_total": "إجمالي العمليات المرفوضة",
    "confidential_views": "اطلاع على مستندات سرية", "confidential_downloads": "تنزيل مستندات سرية",
    "confidential_prints": "طباعة مستندات سرية", "role_permission_changes": "تغييرات الأدوار والصلاحيات",
    "active_temporary_grants": "صلاحيات وصول مؤقتة نشطة", "open_security_events": "أحداث أمنية مفتوحة",
    "open_access_requests": "طلبات وصول مفتوحة",
    # column keys
    "month": "الشهر", "incoming": "وارد", "outgoing": "صادر", "internal": "داخلي", "name": "الاسم", "count": "العدد",
    "code": "الرمز", "rank": "الترتيب", "status": "الحالة", "label": "البيان", "doc_code": "رقم المستند",
    "title": "العنوان", "missing": "البيانات الناقصة", "at": "التاريخ", "action": "الإجراء", "summary": "الوصف",
    "actor": "المنفذ", "stage_key": "رمز المرحلة", "stage": "المرحلة", "avg_hours": "متوسط المدة (ساعة)",
    "active": "نشطة", "avg_waiting_hours": "متوسط الانتظار (ساعة)", "created": "أُنشئ", "closed": "أُغلق",
    "user": "الموظف", "open": "مفتوحة", "department": "الإدارة", "day": "اليوم", "ip": "عنوان IP",
    "target_type": "نوع الهدف", "target": "الهدف", "confidentiality": "درجة السرية", "grantee": "الممنوح له",
    "grantee_type": "نوع الممنوح له", "actions": "الإجراءات", "expires_at": "ينتهي في", "source": "المصدر",
    "severity": "الخطورة", "result": "النتيجة", "request_number": "رقم الطلب", "kind": "النوع",
}
SERIES_TITLES = {
    "per_period": "عدد الخطابات خلال الفترة", "incoming_register": "دفتر الوارد", "outgoing_register": "دفتر الصادر",
    "internal_register": "الخطابات الداخلية", "by_entity": "أكثر الجهات مراسلة",
    "letters_per_month": "الخطابات شهريًا", "by_document_type": "حسب نوع المستند", "by_department": "حسب الإدارة",
    "by_confidentiality": "حسب درجة السرية", "archive_status": "حالة الأرشفة", "letters_archive_status": "أرشفة الخطابات",
    "missing_metadata_sample": "مستندات ببيانات ناقصة", "recent_activity": "آخر نشاط أرشيفي",
    "by_status": "حسب الحالة", "by_type": "حسب نوع الطلب", "per_month": "شهريًا", "stage_durations": "متوسط مدة المراحل",
    "bottlenecks": "الاختناقات", "workload_per_assignee": "عبء العمل لكل موظف", "per_department": "حسب الإدارة",
    "failed_logins_per_day": "الدخول الفاشل يوميًا", "failed_logins_top_ips": "أكثر عناوين IP فشلًا",
    "access_denied_by_target": "رفض الوصول حسب نوع الهدف", "confidential_document_actions": "عمليات على مستندات سرية",
    "top_confidential_documents": "أكثر المستندات السرية اطلاعًا", "role_changes": "تغييرات الأدوار والصلاحيات",
    "temporary_grants": "الصلاحيات المؤقتة النشطة", "security_events": "الأحداث الأمنية",
}
STATUS_AR = {
    "draft": "مسودة", "submitted": "مقدم", "in_progress": "قيد التنفيذ", "pending_closure": "بانتظار الإغلاق",
    "closed": "مغلق", "rejected": "مرفوض", "cancelled": "ملغى", "pending": "معلقة", "assigned": "مسندة",
    "under_review": "قيد المراجعة", "blocked": "متوقفة", "returned": "معادة", "completed": "منجزة",
    "archived": "مؤرشف", "not_archived": "غير مؤرشف", "open": "مفتوح", "acknowledged": "تم الإقرار", "resolved": "مغلق",
}


# ------------------------------------------------------------------ filters --
@dataclass
class ReportFilters:
    date_from: date | None = None
    date_to: date | None = None
    department_id: str | None = None
    type: str | None = None

    def bounds(self) -> tuple[datetime | None, datetime | None]:
        start = datetime.combine(self.date_from, time.min) if self.date_from else None
        end = datetime.combine(self.date_to + timedelta(days=1), time.min) if self.date_to else None
        return start, end

    def as_dict(self) -> dict:
        return {k: iso(v) for k, v in asdict(self).items() if v not in (None, "")}


def report_filters(date_from: date | None = Query(None), date_to: date | None = Query(None),
                   department_id: str | None = Query(None), type: str | None = Query(None)) -> ReportFilters:
    if date_from and date_to and date_from > date_to:
        raise Validation("تاريخ البداية بعد تاريخ النهاية")
    return ReportFilters(date_from, date_to, department_id or None, type or None)


LETTERS_VIEW = ("reports.view", "letters.incoming.view", "letters.outgoing.view", "letters.incoming.create")
LETTERS_EXPORT = ("reports.export", "letters.incoming.create", "letters.dispatch")


def can_open(ctx: Ctx, key: str) -> bool:
    if key == "letters":
        return any(ctx.can_any_scope(p) for p in LETTERS_VIEW)
    return key in REPORTS and ctx.can_any_scope(REPORTS[key][1])


def can_export(ctx: Ctx, key: str) -> bool:
    if key == "letters":
        return any(ctx.can_any_scope(p) for p in LETTERS_EXPORT)
    return ctx.can_any_scope("reports.export")


def check_access(ctx: Ctx, key: str, f: ReportFilters) -> str | None:
    """Return an Arabic reason when the caller may not run this report with these filters."""
    if key not in REPORTS:
        return "التقرير غير موجود"
    perm = REPORTS[key][1]
    if not can_open(ctx, key):
        return "لا تملك صلاحية عرض هذا التقرير"
    if key == "letters":
        return None  # rows are limited by the document access policy itself
    if f.department_id:
        units = ctx.units_for(perm)
        if units is not None and f.department_id not in units:
            return "الإدارة المحددة خارج نطاق صلاحياتك في التقارير"
    return None


def authorize(ctx: Ctx, key: str, f: ReportFilters) -> None:
    if key not in REPORTS:
        raise NotFound("التقرير غير موجود")
    perm = REPORTS[key][1]
    if not can_open(ctx, key):
        ctx.require(perm, target_type="report", target_id=key)
    reason = check_access(ctx, key, f)
    if reason:
        ctx.deny(f"report:{key}", "report", key, reason)
        raise Forbidden(reason)


# ----------------------------------------------------------------- helpers ---
def _hours(a: datetime | None, b: datetime | None) -> float | None:
    if not a or not b:
        return None
    return (b - a).total_seconds() / 3600


def _avg(vals: list[float]) -> float | None:
    vals = [v for v in vals if v is not None]
    return round(sum(vals) / len(vals), 1) if vals else None


def _pct(n: int, d: int) -> float:
    return round(100.0 * n / d, 1) if d else 0.0


def _month_key(y, m) -> str:
    return f"{int(y):04d}-{int(m):02d}"


def _resolve_doc_type(db, t: str | None):
    if not t:
        return None
    dt = db.get(DocumentType, t) or db.execute(select(DocumentType).where(DocumentType.code == t)).scalar_one_or_none()
    return dt.id if dt else ""


def _resolve_req_type(db, t: str | None):
    if not t:
        return None
    rt = db.get(RequestType, t) or db.execute(select(RequestType).where(RequestType.code == t)).scalar_one_or_none()
    return rt.id if rt else ""


def visible_tasks_filter(ctx: Ctx):
    """Tasks the caller is/was assigned to, created, or that sit in units where tasks.view_department applies."""
    if ctx.user is None:
        return false()
    units = ctx.units_for("tasks.view_department")
    if units is None:
        return true()
    assigned = select(TaskAssignee.task_id).where(TaskAssignee.user_id == ctx.uid)
    conds = [Task.created_by == ctx.uid, Task.id.in_(assigned)]
    if units:
        conds.append(Task.department_id.in_(units))
    return or_(*conds)


def _name_rows(counts: list[tuple], names: dict, unknown: str = "غير محدد") -> list[dict]:
    out = [{"id": k, "name": names.get(k) or unknown, "count": int(n)} for k, n in counts]
    return sorted(out, key=lambda r: -r["count"])


# ---------------------------------------------------------- archive report --
def _archive(ctx: Ctx, f: ReportFilters) -> tuple[dict, dict]:
    db = ctx.db
    start, end = f.bounds()
    base = [doc_access.visible_filter(ctx), Document.status != "disposed"]
    units = ctx.units_for("reports.view")
    if units is not None:
        base.append(Document.department_id.in_(units) if units else false())
    if f.department_id:
        base.append(Document.department_id == f.department_id)
    type_id = _resolve_doc_type(db, f.type)
    if type_id is not None:
        base.append(Document.document_type_id == type_id if type_id else false())
    dconds = list(base)
    if start:
        dconds.append(Document.created_at >= start)
    if end:
        dconds.append(Document.created_at < end)
    lconds = list(base)
    if start:
        lconds.append(Letter.registered_at >= start)
    if end:
        lconds.append(Letter.registered_at < end)

    def dcount(*extra) -> int:
        return db.execute(select(func.count()).select_from(Document).where(*dconds, *extra)).scalar() or 0

    levels = level_map(db)
    types = {t.id: t for t in db.execute(select(DocumentType)).scalars()}
    total = dcount()
    archived = dcount(Document.status == "archived")
    conf_ids = [lv.id for lv in levels.values() if lv.rank >= 3]
    confidential = dcount(Document.confidentiality_level_id.in_(conf_ids)) if conf_ids else 0

    by_type = db.execute(select(Document.document_type_id, func.count()).where(*dconds).group_by(Document.document_type_id)).all()
    by_dept = db.execute(select(Document.department_id, func.count()).where(*dconds).group_by(Document.department_id)).all()
    by_level = db.execute(select(Document.confidentiality_level_id, func.count()).where(*dconds)
                          .group_by(Document.confidentiality_level_id)).all()
    dept_names = unit_names(db, [d for d, _ in by_dept])

    ljoin = select(Letter.direction, func.count()).join(Document, Document.id == Letter.document_id)
    letters = {d: n for d, n in db.execute(ljoin.where(*lconds).group_by(Letter.direction)).all()}
    y, m = extract("year", Letter.registered_at), extract("month", Letter.registered_at)
    monthly: dict[str, dict] = {}
    for yy, mm, direction, n in db.execute(select(y, m, Letter.direction, func.count()).join(
            Document, Document.id == Letter.document_id).where(*lconds).group_by(y, m, Letter.direction)).all():
        k = _month_key(yy, mm)
        monthly.setdefault(k, {"month": k, "incoming": 0, "outgoing": 0, "internal": 0})[direction] = int(n)
    letter_arch = db.execute(select(Letter.archive_status, func.count()).join(Document, Document.id == Letter.document_id)
                             .where(*lconds).group_by(Letter.archive_status)).all()

    # completeness (bounded): documents not yet archived
    max_check = 500
    pending_docs = db.execute(select(Document).where(*dconds, Document.status != "archived")
                              .order_by(Document.created_at.desc()).limit(max_check)).scalars().all()
    missing_meta = incomplete = 0
    sample = []
    for d in pending_docs:
        checks = completeness(db, d)
        bad = [c for c in checks if not c["ok"]]
        if bad:
            incomplete += 1
        bad_meta = [c for c in bad if c["key"] in METADATA_CHECKS]
        if bad_meta:
            missing_meta += 1
            if len(sample) < 20:
                sample.append({"id": d.id, "doc_code": d.doc_code, "title": d.title,
                               "missing": [c["label"] for c in bad_meta]})

    act_conds = [ActivityEvent.entity_type == "document", *base]
    if start:
        act_conds.append(ActivityEvent.created_at >= start)
    if end:
        act_conds.append(ActivityEvent.created_at < end)
    acts = db.execute(select(ActivityEvent, Document.doc_code).join(Document, Document.id == ActivityEvent.entity_id)
                      .where(*act_conds).order_by(ActivityEvent.created_at.desc()).limit(15)).all()
    actors = user_names(db, [a.actor_id for a, _ in acts])

    summary = {
        "documents_total": total, "letters_incoming": letters.get("incoming", 0),
        "letters_outgoing": letters.get("outgoing", 0), "letters_internal": letters.get("internal", 0),
        "archived": archived, "pending_archive": total - archived, "confidential_plus": confidential,
        "missing_metadata": missing_meta, "incomplete_for_archive": incomplete,
        "completeness_checked": len(pending_docs),
    }
    series = {
        "letters_per_month": [monthly[k] for k in sorted(monthly)],
        "by_document_type": _name_rows(by_type, {k: t.name_ar for k, t in types.items()}),
        "by_department": _name_rows(by_dept, dept_names),
        "by_confidentiality": sorted([{
            "id": lid, "code": levels[lid].code if lid in levels else None,
            "name": levels[lid].name_ar if lid in levels else "غير محدد",
            "rank": levels[lid].rank if lid in levels else None,
            "color": levels[lid].color if lid in levels else None, "count": int(n)} for lid, n in by_level],
            key=lambda r: r["rank"] or 0),
        "archive_status": [{"status": "archived", "label": "مؤرشف", "count": archived},
                           {"status": "pending", "label": "بانتظار الأرشفة", "count": total - archived}],
        "letters_archive_status": [{"status": s, "label": STATUS_AR.get(s, s), "count": int(n)} for s, n in letter_arch],
        "missing_metadata_sample": sample,
        "recent_activity": [{"at": iso(a.created_at), "doc_code": code, "document_id": a.entity_id, "action": a.action,
                             "summary": a.summary, "actor": actors.get(a.actor_id)} for a, code in acts],
    }
    return summary, series


# --------------------------------------------------------- workflow report --
def _workflow(ctx: Ctx, f: ReportFilters) -> tuple[dict, dict]:
    db = ctx.db
    now = utcnow()
    start, end = f.bounds()
    rconds = [visible_requests_filter(ctx)]
    units = ctx.units_for("reports.view")
    if units is not None:
        rconds.append(Request.department_id.in_(units) if units else false())
    if f.department_id:
        rconds.append(Request.department_id == f.department_id)
    rt_id = _resolve_req_type(db, f.type)
    if rt_id is not None:
        rconds.append(Request.request_type_id == rt_id if rt_id else false())
    if start:
        rconds.append(Request.created_at >= start)
    if end:
        rconds.append(Request.created_at < end)
    reqs = db.execute(select(Request.id, Request.status, Request.department_id, Request.request_type_id, Request.deadline,
                             Request.submitted_at, Request.created_at, Request.closed_at).where(*rconds)).all()
    stages = db.execute(select(WorkflowInstanceStage.request_id, WorkflowInstanceStage.stage_key,
                               WorkflowInstanceStage.name_ar, WorkflowInstanceStage.kind, WorkflowInstanceStage.status,
                               WorkflowInstanceStage.started_at, WorkflowInstanceStage.completed_at,
                               WorkflowInstanceStage.due_at, WorkflowInstanceStage.decision).where(
        WorkflowInstanceStage.request_id.in_(select(Request.id).where(*rconds)))).all()

    non_draft = [r for r in reqs if r.status != "draft"]
    by_status: dict[str, int] = {}
    by_dept: dict[str | None, dict] = {}
    by_type: dict[str, int] = {}
    monthly: dict[str, dict] = {}
    overdue = 0
    durations = []
    for r in reqs:
        by_status[r.status] = by_status.get(r.status, 0) + 1
        if r.status == "draft":
            continue
        is_open = r.status in OPEN_REQ
        late = is_open and r.deadline is not None and r.deadline < now
        overdue += late
        d = by_dept.setdefault(r.department_id, {"total": 0, "open": 0, "completed": 0, "overdue": 0})
        d["total"] += 1
        d["open"] += is_open
        d["completed"] += r.status == "closed"
        d["overdue"] += late
        by_type[r.request_type_id] = by_type.get(r.request_type_id, 0) + 1
        k = _month_key(r.created_at.year, r.created_at.month)
        monthly.setdefault(k, {"month": k, "created": 0, "closed": 0})["created"] += 1
        if r.status == "closed" and r.closed_at:
            durations.append(_hours(r.submitted_at or r.created_at, r.closed_at))
            kc = _month_key(r.closed_at.year, r.closed_at.month)
            monthly.setdefault(kc, {"month": kc, "created": 0, "closed": 0})["closed"] += 1

    stage_dur: dict[str, dict] = {}
    bottle: dict[str, dict] = {}
    in_wf, rework = set(), set()
    for s in stages:
        in_wf.add(s.request_id)
        if s.status == "returned" or s.decision == "returned":
            rework.add(s.request_id)
        if s.status == "completed" and s.started_at and s.completed_at:
            e = stage_dur.setdefault(s.stage_key, {"stage_key": s.stage_key, "stage": s.name_ar, "kind": s.kind, "_h": []})
            e["_h"].append(_hours(s.started_at, s.completed_at))
        if s.status == "active":
            b = bottle.setdefault(s.stage_key, {"stage_key": s.stage_key, "stage": s.name_ar, "kind": s.kind,
                                                "active": 0, "overdue": 0, "_w": []})
            b["active"] += 1
            b["overdue"] += bool(s.due_at and s.due_at < now)
            b["_w"].append(_hours(s.started_at, now))
    stage_rows = []
    for e in stage_dur.values():
        stage_rows.append({"stage_key": e["stage_key"], "stage": e["stage"], "kind": e["kind"], "count": len(e["_h"]),
                           "avg_hours": _avg(e["_h"])})
    stage_rows.sort(key=lambda r: -(r["avg_hours"] or 0))
    bottlenecks = []
    for b in bottle.values():
        bottlenecks.append({"stage_key": b["stage_key"], "stage": b["stage"], "kind": b["kind"], "active": b["active"],
                            "overdue": b["overdue"], "avg_waiting_hours": _avg(b["_w"])})
    bottlenecks.sort(key=lambda r: (-r["overdue"], -r["active"]))

    names = unit_names(db, list(by_dept))
    types = {t.id: t.name_ar for t in db.execute(select(RequestType)).scalars()}
    active_stages = sum(b["active"] for b in bottlenecks)
    summary = {
        "total": len(non_draft), "drafts": by_status.get("draft", 0), "completed": by_status.get("closed", 0),
        "pending": sum(by_status.get(s, 0) for s in OPEN_REQ), "rejected": by_status.get("rejected", 0),
        "cancelled": by_status.get("cancelled", 0), "overdue": overdue, "avg_completion_hours": _avg(durations),
        "requests_in_workflow": len(in_wf), "requests_with_rework": len(rework), "rework_rate": _pct(len(rework), len(in_wf)),
        "active_stages": active_stages, "overdue_stages": sum(b["overdue"] for b in bottlenecks),
    }
    series = {
        "by_status": [{"status": s, "label": STATUS_AR.get(s, s), "count": n} for s, n in sorted(by_status.items(), key=lambda x: -x[1])],
        "by_department": sorted([{"id": k, "name": names.get(k) or "غير محدد", **v} for k, v in by_dept.items()],
                                key=lambda r: -r["total"]),
        "by_type": _name_rows(list(by_type.items()), types),
        "per_month": [monthly[k] for k in sorted(monthly)],
        "stage_durations": stage_rows,
        "bottlenecks": bottlenecks[:10],
    }
    return summary, series


# ------------------------------------------------------------ tasks report --
def _tasks(ctx: Ctx, f: ReportFilters) -> tuple[dict, dict]:
    db = ctx.db
    now = utcnow()
    start, end = f.bounds()
    tconds = [visible_tasks_filter(ctx), Task.status != "draft"]
    units = ctx.units_for("reports.view")
    if units is not None:
        tconds.append(Task.department_id.in_(units) if units else false())
    if f.department_id:
        tconds.append(Task.department_id == f.department_id)
    rt_id = _resolve_req_type(db, f.type)
    if rt_id is not None:
        tconds.append(Task.request_id.in_(select(Request.id).where(Request.request_type_id == rt_id)) if rt_id else false())
    if start:
        tconds.append(Task.created_at >= start)
    if end:
        tconds.append(Task.created_at < end)
    tasks = db.execute(select(Task.id, Task.status, Task.department_id, Task.due_at, Task.completed_at).where(*tconds)).all()
    info = {t.id: t for t in tasks}
    by_status: dict[str, int] = {}
    per_dept: dict[str | None, dict] = {}
    overdue = on_time = completed_with_due = 0
    for t in tasks:
        by_status[t.status] = by_status.get(t.status, 0) + 1
        is_open = t.status in OPEN_TASK
        late = is_open and t.due_at is not None and t.due_at < now
        overdue += late
        if t.status == "completed" and t.due_at:
            completed_with_due += 1
            on_time += bool(t.completed_at and t.completed_at <= t.due_at)
        d = per_dept.setdefault(t.department_id, {"total": 0, "open": 0, "completed": 0, "overdue": 0})
        d["total"] += 1
        d["open"] += is_open
        d["completed"] += t.status == "completed"
        d["overdue"] += late
    workload: dict[str, dict] = {}
    if info:
        rows = db.execute(select(TaskAssignee.task_id, TaskAssignee.user_id, TaskAssignee.is_active).where(
            TaskAssignee.task_id.in_(select(Task.id).where(*tconds)), TaskAssignee.role != "reviewer")).all()
        counted = set()
        for tid, uid, active in rows:
            t = info.get(tid)
            if not t or (tid, uid) in counted:
                continue
            w = workload.setdefault(uid, {"open": 0, "overdue": 0, "completed": 0})
            if t.status in OPEN_TASK and active:
                counted.add((tid, uid))
                w["open"] += 1
                w["overdue"] += bool(t.due_at and t.due_at < now)
            elif t.status == "completed":
                counted.add((tid, uid))
                w["completed"] += 1
    names = user_names(db, list(workload))
    dnames = unit_names(db, list(per_dept))
    summary = {
        "total": len(tasks), "completed": by_status.get("completed", 0),
        "pending": sum(by_status.get(s, 0) for s in OPEN_TASK), "overdue": overdue,
        "blocked": by_status.get("blocked", 0), "returned": by_status.get("returned", 0),
        "cancelled": by_status.get("cancelled", 0), "on_time_rate": _pct(on_time, completed_with_due),
    }
    series = {
        "by_status": [{"status": s, "label": STATUS_AR.get(s, s), "count": n} for s, n in sorted(by_status.items(), key=lambda x: -x[1])],
        "workload_per_assignee": sorted([{"id": u, "user": names.get(u) or "—", **v} for u, v in workload.items()],
                                        key=lambda r: (-r["open"], -r["overdue"])),
        "per_department": sorted([{"id": k, "name": dnames.get(k) or "غير محدد", **v} for k, v in per_dept.items()],
                                 key=lambda r: -r["total"]),
    }
    return summary, series


# --------------------------------------------------------- security report --
def _security(ctx: Ctx, f: ReportFilters) -> tuple[dict, dict]:
    db = ctx.db
    now = utcnow()
    start, end = f.bounds()
    units = ctx.units_for("reports.security")
    aconds = []
    if start:
        aconds.append(AuditLog.created_at >= start)
    if end:
        aconds.append(AuditLog.created_at < end)
    actor_conds = list(aconds)
    if units is not None:
        scoped_users = select(User.id).join(Employee, Employee.id == User.employee_id).where(
            Employee.primary_org_unit_id.in_(list(units)))
        actor_conds.append(AuditLog.actor_user_id.in_(scoped_users))
    doc_scope = []
    if units is not None:
        doc_scope.append(Document.department_id.in_(units) if units else false())
    if f.department_id:
        doc_scope.append(Document.department_id == f.department_id)

    def acount(*c) -> int:
        return db.execute(select(func.count()).select_from(AuditLog).where(*actor_conds, *c)).scalar() or 0

    failed = acount(AuditLog.action == "login_failed")
    denied = acount(AuditLog.action == "access_denied")
    denied_total = acount(AuditLog.result == "denied")
    day = func.date(AuditLog.created_at)
    per_day = db.execute(select(day, func.count()).where(*actor_conds, AuditLog.action == "login_failed")
                         .group_by(day).order_by(day)).all()
    top_ips = db.execute(select(AuditLog.ip, func.count()).where(*actor_conds, AuditLog.action == "login_failed")
                         .group_by(AuditLog.ip).order_by(func.count().desc()).limit(10)).all()
    denied_by_target = db.execute(select(AuditLog.target_type, func.count()).where(*actor_conds, AuditLog.action == "access_denied")
                                  .group_by(AuditLog.target_type).order_by(func.count().desc())).all()

    sens_base = select(AuditLog.action, func.count()).join(Document, Document.id == AuditLog.target_id).join(
        ConfidentialityLevel, ConfidentialityLevel.id == Document.confidentiality_level_id).where(
        AuditLog.target_type == "document", AuditLog.action.in_(SENSITIVE_DOC_ACTIONS), ConfidentialityLevel.rank >= 3,
        *aconds, *doc_scope)
    sens = {a: int(n) for a, n in db.execute(sens_base.group_by(AuditLog.action)).all()}
    top_docs = db.execute(select(Document.id, Document.doc_code, ConfidentialityLevel.name_ar, func.count()).select_from(AuditLog)
                          .join(Document, Document.id == AuditLog.target_id)
                          .join(ConfidentialityLevel, ConfidentialityLevel.id == Document.confidentiality_level_id)
                          .where(AuditLog.target_type == "document", AuditLog.action.in_(SENSITIVE_DOC_ACTIONS),
                                 ConfidentialityLevel.rank >= 3, *aconds, *doc_scope)
                          .group_by(Document.id, Document.doc_code, ConfidentialityLevel.name_ar)
                          .order_by(func.count().desc()).limit(10)).all()

    role_cond = or_(*[AuditLog.action.like(p) for p in ROLE_CHANGE_PATTERNS])
    role_changes = acount(role_cond, AuditLog.result == "success")
    recent_roles = db.execute(select(AuditLog).where(*actor_conds, role_cond, AuditLog.result == "success")
                              .order_by(AuditLog.seq.desc()).limit(20)).scalars().all()

    gconds = [DocumentAccessGrant.revoked_at.is_(None), DocumentAccessGrant.expires_at.is_not(None),
              DocumentAccessGrant.expires_at > now,
              or_(DocumentAccessGrant.starts_at.is_(None), DocumentAccessGrant.starts_at <= now), *doc_scope]
    grants = db.execute(select(DocumentAccessGrant, Document.doc_code).join(Document, Document.id == DocumentAccessGrant.document_id)
                        .where(*gconds).order_by(DocumentAccessGrant.expires_at)).all()
    gu = user_names(db, [g.grantee_id for g, _ in grants if g.grantee_type == "user"])
    gun = unit_names(db, [g.grantee_id for g, _ in grants if g.grantee_type == "org_unit"])
    roles = {r.id: r.name_ar for r in db.execute(select(Role)).scalars()}

    ev_counts = db.execute(select(SecurityEvent.status, SecurityEvent.severity, func.count()).where(
        *([SecurityEvent.created_at >= start] if start else []), *([SecurityEvent.created_at < end] if end else []))
        .group_by(SecurityEvent.status, SecurityEvent.severity)).all()
    open_events = sum(int(n) for s, _, n in ev_counts if s != "resolved")

    summary = {
        "failed_logins": failed, "access_denied": denied, "denied_total": denied_total,
        "confidential_views": sens.get("document.view_original", 0),
        "confidential_downloads": sens.get("document.download", 0),
        "confidential_prints": sens.get("document.print", 0),
        "role_permission_changes": role_changes, "active_temporary_grants": len(grants),
        "open_security_events": open_events,
    }
    series = {
        "failed_logins_per_day": [{"day": iso(d) if not isinstance(d, str) else d, "count": int(n)} for d, n in per_day],
        "failed_logins_top_ips": [{"ip": ip or "—", "count": int(n)} for ip, n in top_ips],
        "access_denied_by_target": [{"target_type": t or "—", "count": int(n)} for t, n in denied_by_target],
        "confidential_document_actions": [{"action": a, "label": {"document.view_original": "اطلاع",
                                                                   "document.download": "تنزيل",
                                                                   "document.print": "طباعة"}[a], "count": sens.get(a, 0)}
                                          for a in SENSITIVE_DOC_ACTIONS],
        "top_confidential_documents": [{"id": i, "doc_code": c, "confidentiality": lv, "count": int(n)} for i, c, lv, n in top_docs],
        "role_changes": [{"at": iso(e.created_at), "actor": e.actor_label, "action": e.action,
                          "target_type": e.target_type, "target": e.target_id} for e in recent_roles],
        "temporary_grants": [{"id": g.id, "doc_code": code, "document_id": g.document_id, "grantee_type": g.grantee_type,
                              "grantee": (gu if g.grantee_type == "user" else gun if g.grantee_type == "org_unit" else roles).get(g.grantee_id) or g.grantee_id,
                              "actions": g.actions or [], "expires_at": iso(g.expires_at), "source": g.source}
                             for g, code in grants[:100]],
        "security_events": [{"status": s, "label": STATUS_AR.get(s, s), "severity": sev, "count": int(n)} for s, sev, n in ev_counts],
    }
    return summary, series


DIR_AR = {"incoming": "وارد", "outgoing": "صادر", "internal": "داخلي"}
LETTER_STATUS_AR = {"registered": "مسجل", "routed": "محوّل", "in_progress": "قيد المعالجة", "under_review": "قيد المراجعة",
                    "completed": "منجز", "archived": "مؤرشف", "draft": "مسودة", "returned": "معاد للتعديل", "approved": "معتمد",
                    "issued": "صادر رسميًا", "dispatched": "مُرسل", "delivered": "مُسلَّم", "cancelled": "ملغى"}


def _letters(ctx: Ctx, f: ReportFilters) -> tuple[dict, dict]:
    """The register (دفتر الوارد/الصادر) for the chosen period; `type` = incoming | outgoing | internal."""
    from ..models import AddressedEntity, Correspondent, Letter, LetterRecipient, User
    db = ctx.db
    start, end = f.bounds()
    when = func.coalesce(Letter.issue_date, Letter.registered_at)
    conds = [doc_access.visible_filter(ctx), Document.status != "disposed"]
    if start:
        conds.append(when >= start)
    if end:
        conds.append(when < end)
    if f.type in DIR_AR:
        conds.append(Letter.direction == f.type)
    if f.department_id:
        conds.append(Letter.department_id == f.department_id)
    rows = db.execute(select(Letter).join(Document, Document.id == Letter.document_id).where(*conds)
                      .order_by(when.desc())).scalars().all()
    units = unit_names(db, [lt.department_id for lt in rows] + [lt.recipient_unit_id for lt in rows])
    corr = {c.id: c for c in db.execute(select(Correspondent)).scalars()}
    ents = {e.id: e for e in db.execute(select(AddressedEntity)).scalars()}
    rec: dict[str, list[str]] = {}
    if rows:
        for lid, name in db.execute(select(LetterRecipient.letter_id, User.display_name).join(User, User.id == LetterRecipient.user_id).where(
                LetterRecipient.letter_id.in_([lt.id for lt in rows]), LetterRecipient.forwarded_from_id.is_(None))):
            rec.setdefault(lid, []).append(name)

    def day(lt):
        return (lt.issue_date or lt.registered_at)

    def base(lt):
        return {"id": lt.id, "letter_number": lt.letter_number or "—", "date": iso((day(lt) or lt.registered_at).date()),
                "subject": lt.subject, "status_ar": LETTER_STATUS_AR.get(lt.status, lt.status),
                "archive_ar": "مؤرشف" if lt.archive_status == "archived" else "غير مؤرشف"}
    incoming, outgoing, internal = [], [], []
    for lt in rows:
        b = base(lt)
        if lt.direction == "incoming":
            b.update(entity=lt.external_entity, department=units.get(lt.department_id), recipients="، ".join(rec.get(lt.id, [])) or None,
                     external_ref=lt.external_ref_number)
            incoming.append(b)
        elif lt.direction == "outgoing":
            c, e = corr.get(lt.correspondent_id), ents.get(lt.addressed_entity_id)
            b.update(entity=(f"{e.code} — {e.name}" if e else lt.external_entity), issuer=(f"{c.code} — {c.name}" if c else None),
                     department=units.get(lt.department_id))
            outgoing.append(b)
        else:
            b.update(department=units.get(lt.department_id), entity=units.get(lt.recipient_unit_id))
            internal.append(b)
    # per day for short periods, per week (Saturday start) for longer ones
    span = ((end - start).days if start and end else 999)
    buckets: dict[str, dict] = {}
    for lt in rows:
        d = day(lt).date()
        key = d if span <= 31 else d - timedelta(days=(d.weekday() - 5) % 7)
        b = buckets.setdefault(key.isoformat(), {"period": key.isoformat(), "incoming": 0, "outgoing": 0, "internal": 0})
        b[lt.direction] += 1
    by_entity: dict[str, int] = {}
    for x in incoming + outgoing:
        if x.get("entity"):
            by_entity[x["entity"]] = by_entity.get(x["entity"], 0) + 1
    summary = {"total": len(rows), "letters_incoming": len(incoming), "letters_outgoing": len(outgoing),
               "letters_internal": len(internal), "archived": sum(1 for lt in rows if lt.archive_status == "archived"),
               "pending_archive": sum(1 for lt in rows if lt.archive_status != "archived")}
    series = {"per_period": [buckets[k] for k in sorted(buckets)],
              "incoming_register": incoming, "outgoing_register": outgoing, "internal_register": internal,
              "by_entity": sorted([{"name": k, "count": v} for k, v in by_entity.items()], key=lambda r: -r["count"])[:20]}
    return summary, series


BUILDERS = {"letters": _letters, "archive": _archive, "workflow": _workflow, "tasks": _tasks, "security": _security}


def build(ctx: Ctx, key: str, f: ReportFilters) -> dict:
    """Run a report for ctx (callers must have authorised it first)."""
    summary, series = BUILDERS[key](ctx, f)
    return {
        "key": key, "title": REPORTS[key][0], "generated_at": iso(utcnow()), "filters": f.as_dict(),
        "summary": summary, "summary_labels": {k: LABELS.get(k, k) for k in summary},
        "series": series, "series_titles": {k: SERIES_TITLES.get(k, k) for k in series},
        "scope": "global" if ctx.units_for(REPORTS[key][1]) is None else "department",
    }


# ------------------------------------------------------------------ export --
def _cell(v):
    if v is None:
        return ""
    if isinstance(v, bool):
        return "نعم" if v else "لا"
    if isinstance(v, (list, tuple)):
        return "، ".join(str(x) for x in v)
    if isinstance(v, dict):
        return json.dumps(v, ensure_ascii=False)
    if isinstance(v, str) and v[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + v  # neutralise spreadsheet formula injection
    return v


def to_tables(rep: dict) -> list[tuple[str, list[str], list[list]]]:
    tables = [("الملخص", ["البند", "القيمة"], [[LABELS.get(k, k), _cell(v)] for k, v in rep["summary"].items()])]
    for name, rows in rep["series"].items():
        cols: list[str] = []
        for r in rows:
            for k in r:
                if k not in cols and k != "id" and not k.endswith("_id"):
                    cols.append(k)
        if not cols:
            cols = ["count"]
        tables.append((SERIES_TITLES.get(name, name), [LABELS.get(c, c) for c in cols],
                       [[_cell(r.get(c)) for c in cols] for r in rows]))
    return tables


def _filters_text(rep: dict) -> str:
    f = rep.get("filters") or {}
    names = {"date_from": "من", "date_to": "إلى", "department_id": "الإدارة", "type": "النوع"}
    if rep.get("key") == "letters" and f.get("type") in DIR_AR:
        f = {**f, "type": DIR_AR[f["type"]]}
    return " | ".join(f"{names.get(k, k)}: {v}" for k, v in f.items()) or "بدون مرشحات"


def export_xlsx(rep: dict) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font

    wb = Workbook()
    used: set[str] = set()
    bold = Font(bold=True)
    for i, (title, headers, rows) in enumerate(to_tables(rep)):
        ws = wb.active if i == 0 else wb.create_sheet()
        name = "".join(ch for ch in title if ch not in '[]:*?/\\')[:28] or f"Sheet{i + 1}"
        base, n = name, 2
        while name in used:
            name = f"{base[:25]} {n}"
            n += 1
        used.add(name)
        ws.title = name
        ws.sheet_view.rightToLeft = True
        start_row = 1
        if i == 0:
            ws.append([rep["title"]])
            ws.cell(row=1, column=1).font = Font(bold=True, size=14)
            ws.append(["تاريخ الإنشاء", rep["generated_at"]])
            ws.append(["المرشحات", _filters_text(rep)])
            ws.append([])
            start_row = 5
        ws.append(headers)
        for c in range(1, len(headers) + 1):
            cell = ws.cell(row=start_row, column=c)
            cell.font = bold
            cell.alignment = Alignment(horizontal="center")
        for r in rows:
            ws.append(r)
        ws.freeze_panes = ws.cell(row=start_row + 1, column=1)
        for idx, h in enumerate(headers, start=1):
            width = max([len(str(h))] + [len(str(r[idx - 1])) for r in rows[:200] if idx - 1 < len(r)])
            ws.column_dimensions[ws.cell(row=start_row, column=idx).column_letter].width = min(60, max(10, width + 2))
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def export_csv(rep: dict) -> bytes:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow([rep["title"]])
    w.writerow(["تاريخ الإنشاء", rep["generated_at"]])
    w.writerow(["المرشحات", _filters_text(rep)])
    for title, headers, rows in to_tables(rep):
        w.writerow([])
        w.writerow([title])
        w.writerow(headers)
        w.writerows(rows)
    return ("﻿" + buf.getvalue()).encode("utf-8")


# --------------------------------------------------------------- schedules --
def _sched(s: ReportSchedule) -> dict:
    return {"id": s.id, "report_key": s.report_key, "title": REPORTS.get(s.report_key, ("—",))[0],
            "frequency": s.frequency, "filters": s.filters or {}, "is_active": s.is_active,
            "last_run_at": iso(s.last_run_at), "next_run_at": iso(s.next_run_at), "created_at": iso(s.created_at),
            "delivery": "in_app"}


class ScheduleIn(BaseModel):
    report_key: str
    frequency: str = Field(pattern="^(daily|weekly|monthly)$")
    filters: dict = Field(default_factory=dict)
    is_active: bool = True


class ScheduleUpdate(BaseModel):
    frequency: str | None = Field(default=None, pattern="^(daily|weekly|monthly)$")
    filters: dict | None = None
    is_active: bool | None = None


def _clean_filters(raw: dict) -> dict:
    allowed = {"department_id", "type"}
    bad = set(raw) - allowed
    if bad:
        raise Validation("مرشحات غير مدعومة في التقارير المجدولة: " + "، ".join(sorted(bad)))
    out = {}
    for k, v in raw.items():
        if v in (None, ""):
            continue
        if not isinstance(v, str) or len(v) > 64:
            raise Validation("قيمة مرشح غير صالحة")
        out[k] = v
    return out


def _own_schedule(ctx: Ctx, sid: str) -> ReportSchedule:
    s = ctx.db.get(ReportSchedule, sid)
    if not s or s.owner_user_id != ctx.uid:
        raise NotFound()
    return s


@router.get("")
def catalog(ctx: Ctx = Depends(get_ctx)):
    if not any(can_open(ctx, k) for k in REPORTS):
        ctx.require("reports.view")
    items = []
    for key, (title, perm, desc) in REPORTS.items():
        if can_open(ctx, key):
            items.append({"key": key, "title": title, "description": desc, "permission": perm, "can_export": can_export(ctx, key),
                          "scope": "global" if ctx.units_for(perm) is None else "department"})
    return {"items": items, "can_export": ctx.can_any_scope("reports.export"),
            "can_schedule": ctx.can_any_scope("reports.generate"), "export_formats": ["xlsx", "csv"],
            "frequencies": list(FREQUENCIES)}


@router.get("/schedules")
def list_schedules(ctx: Ctx = Depends(get_ctx)):
    ctx.require("reports.generate")
    rows = ctx.db.execute(select(ReportSchedule).where(ReportSchedule.owner_user_id == ctx.uid)
                          .order_by(ReportSchedule.created_at.desc())).scalars().all()
    return {"items": [_sched(s) for s in rows],
            "note": "تُسلَّم التقارير المجدولة كإشعار داخل النظام برابط لعرض التقرير؛ لا يتم إرسالها بالبريد الإلكتروني."}


@router.post("/schedules")
def create_schedule(body: ScheduleIn, ctx: Ctx = Depends(get_ctx)):
    ctx.require("reports.generate")
    filters = _clean_filters(body.filters)
    authorize(ctx, body.report_key, ReportFilters(department_id=filters.get("department_id"), type=filters.get("type")))
    now = utcnow()
    s = ReportSchedule(report_key=body.report_key, owner_user_id=ctx.uid, frequency=body.frequency, filters=filters,
                       is_active=body.is_active, next_run_at=now + timedelta(days=FREQUENCIES[body.frequency]))
    ctx.db.add(s)
    ctx.db.flush()
    ctx.audit("report.schedule_create", "report_schedule", s.id, new={"report": s.report_key, "frequency": s.frequency,
                                                                      "filters": filters})
    ctx.commit()
    return _sched(s)


@router.put("/schedules/{sid}")
def update_schedule(sid: str, body: ScheduleUpdate, ctx: Ctx = Depends(get_ctx)):
    ctx.require("reports.generate")
    s = _own_schedule(ctx, sid)
    old = _sched(s)
    if body.filters is not None:
        filters = _clean_filters(body.filters)
        authorize(ctx, s.report_key, ReportFilters(department_id=filters.get("department_id"), type=filters.get("type")))
        s.filters = filters
    if body.frequency:
        s.frequency = body.frequency
        s.next_run_at = (s.last_run_at or utcnow()) + timedelta(days=FREQUENCIES[body.frequency])
    if body.is_active is not None:
        s.is_active = body.is_active
        if body.is_active and (s.next_run_at is None or s.next_run_at < utcnow()):
            s.next_run_at = utcnow() + timedelta(days=FREQUENCIES[s.frequency])
    ctx.audit("report.schedule_update", "report_schedule", s.id,
              old={k: old[k] for k in ("frequency", "filters", "is_active")},
              new={"frequency": s.frequency, "filters": s.filters, "is_active": s.is_active})
    ctx.commit()
    return _sched(s)


@router.delete("/schedules/{sid}")
def delete_schedule(sid: str, ctx: Ctx = Depends(get_ctx)):
    ctx.require("reports.generate")
    s = _own_schedule(ctx, sid)
    snap = _sched(s)
    ctx.db.delete(s)
    ctx.audit("report.schedule_delete", "report_schedule", sid, old={"report": snap["report_key"], "frequency": snap["frequency"]})
    ctx.commit()
    return {"ok": True}


@router.post("/schedules/{sid}/run")
def run_schedule_now(sid: str, ctx: Ctx = Depends(get_ctx)):
    """Run a schedule immediately (creates the in-app notification with the report link)."""
    ctx.require("reports.generate")
    from ..services import report_jobs
    s = _own_schedule(ctx, sid)
    res = report_jobs.run_schedule(ctx.db, s, utcnow())
    ctx.audit("report.schedule_run", "report_schedule", s.id, new=res)
    ctx.commit()
    return {"result": res, "schedule": _sched(s)}


# ----------------------------------------------------------------- reports --
@router.get("/{key}")
def get_report(key: str, ctx: Ctx = Depends(get_ctx), f: ReportFilters = Depends(report_filters)):
    authorize(ctx, key, f)
    rep = build(ctx, key, f)
    if key == "security":
        ctx.audit("report.view", "report", key, new={"filters": rep["filters"]})
        ctx.commit()
    return rep


@router.get("/{key}/export")
def export_report(key: str, ctx: Ctx = Depends(get_ctx), f: ReportFilters = Depends(report_filters),
                  format: str = Query("xlsx", pattern="^(xlsx|csv)$")):
    if not can_export(ctx, key):
        ctx.require("reports.export", target_type="report", target_id=key)
    authorize(ctx, key, f)
    rep = build(ctx, key, f)
    stamp = utcnow().strftime("%Y%m%d-%H%M")
    if format == "xlsx":
        data = export_xlsx(rep)
        media = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    else:
        data = export_csv(rep)
        media = "text/csv; charset=utf-8"
    fname = f"report-{key}-{stamp}.{format}"
    ctx.audit("report.export", "report", key, new={"format": format, "filters": rep["filters"], "bytes": len(data)})
    ctx.commit()
    return Response(data, media_type=media, headers={"Content-Disposition": f'attachment; filename="{fname}"'})

