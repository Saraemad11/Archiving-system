"""Global, permission-aware search.

Each group applies the same visibility rule as its own module, inside SQL, so a
result outside the caller's scope is never returned:
* employees  -> employees.view scope        * units     -> org.view scope
* requests   -> visible_requests_filter     * tasks     -> assigned / created / tasks.view_department units
* letters    -> the letter's document passes doc_access.visible_filter
* documents  -> visible_filter; full-text hits only where view_original is allowed
* comms      -> communications the caller sent or received
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy import or_, select, true

from ..core.context import Ctx, get_ctx
from ..core.errors import Validation
from ..models import (ArchiveRecord, Communication, Document, DocumentText, Employee, Letter, OrgUnit, Request, Task,
                      User)
from ..services import doc_access
from ..services.requests import visible_requests_filter
from .common import level_map, like, unit_names
from .reports import STATUS_AR, visible_tasks_filter

router = APIRouter(tags=["search"])

LIMIT = 8
GROUPS = {
    "employees": "الموظفون", "units": "الوحدات التنظيمية", "requests": "الطلبات", "tasks": "المهام",
    "letters": "الخطابات", "documents": "المستندات", "comms": "المراسلات الداخلية",
}
DIRECTION_AR = {"incoming": "وارد", "outgoing": "صادر", "internal": "داخلي"}


def _item(type_: str, id_: str, title: str, subtitle: str | None, link: str, **extra) -> dict:
    return {"type": type_, "id": id_, "title": title, "subtitle": subtitle, "link": link, **extra}


def _employees(ctx: Ctx, q: str) -> list[dict]:
    if not ctx.can_any_scope("employees.view"):
        return []
    pat = like(q)
    stmt = (select(Employee, User.username).outerjoin(User, User.employee_id == Employee.id)
            .where(or_(Employee.full_name_ar.ilike(pat), Employee.full_name_en.ilike(pat), Employee.employee_no.ilike(pat),
                       Employee.email.ilike(pat), User.username.ilike(pat), User.display_name.ilike(pat))))
    units = ctx.units_for("employees.view")
    if units is not None:
        if not units:
            return []
        stmt = stmt.where(Employee.primary_org_unit_id.in_(units))
    rows = ctx.db.execute(stmt.order_by(Employee.full_name_ar).limit(LIMIT * 2)).all()
    seen, out = set(), []
    names = unit_names(ctx.db, [e.primary_org_unit_id for e, _ in rows])
    for e, uname in rows:
        if e.id in seen:
            continue
        seen.add(e.id)
        sub = " — ".join(x for x in (e.employee_no, names.get(e.primary_org_unit_id), f"@{uname}" if uname else None) if x)
        out.append(_item("employee", e.id, e.full_name_ar, sub, f"/employees/{e.id}"))
        if len(out) >= LIMIT:
            break
    return out


def _units(ctx: Ctx, q: str) -> list[dict]:
    if not ctx.can_any_scope("org.view"):
        return []
    pat = like(q)
    stmt = select(OrgUnit).where(or_(OrgUnit.name_ar.ilike(pat), OrgUnit.name_en.ilike(pat), OrgUnit.code.ilike(pat)))
    units = ctx.units_for("org.view")
    if units is not None:
        if not units:
            return []
        stmt = stmt.where(OrgUnit.id.in_(units))
    rows = ctx.db.execute(stmt.order_by(OrgUnit.sort_order, OrgUnit.name_ar).limit(LIMIT)).scalars().all()
    parents = unit_names(ctx.db, [u.parent_id for u in rows])
    return [_item("unit", u.id, u.name_ar, " — ".join(x for x in (u.code, parents.get(u.parent_id)) if x) or None,
                  f"/org/units/{u.id}") for u in rows]


def _requests(ctx: Ctx, q: str) -> list[dict]:
    pat = like(q)
    rows = ctx.db.execute(select(Request).where(visible_requests_filter(ctx), or_(
        Request.request_number.ilike(pat), Request.title.ilike(pat), Request.external_ref.ilike(pat)))
        .order_by(Request.created_at.desc()).limit(LIMIT)).scalars().all()
    return [_item("request", r.id, r.title, f"{r.request_number} — {STATUS_AR.get(r.status, r.status)}", f"/requests/{r.id}")
            for r in rows]


def _tasks(ctx: Ctx, q: str) -> list[dict]:
    pat = like(q)
    rows = ctx.db.execute(select(Task).where(visible_tasks_filter(ctx), or_(Task.task_number.ilike(pat), Task.title.ilike(pat)))
                          .order_by(Task.created_at.desc()).limit(LIMIT)).scalars().all()
    return [_item("task", t.id, t.title, f"{t.task_number} — {STATUS_AR.get(t.status, t.status)}", f"/tasks/{t.id}")
            for t in rows]


def _code_match(q: str) -> list:
    """ب٩٩ – هـ٥٠, ب99-ه50, B99-H50 … all find the same letter code."""
    from ..services.outgoing_code import latin
    lat = latin(q)
    return [Letter.number_latin.ilike(like(lat))] if any(ch.isdigit() for ch in lat) else []


def _letters(ctx: Ctx, q: str) -> list[dict]:
    pat = like(q)
    rows = ctx.db.execute(select(Letter).join(Document, Document.id == Letter.document_id).where(
        doc_access.visible_filter(ctx), Document.status != "disposed",
        or_(Letter.letter_number.ilike(pat), Letter.subject.ilike(pat), Letter.external_entity.ilike(pat),
            Letter.external_ref_number.ilike(pat), *_code_match(q))).order_by(Letter.registered_at.desc()).limit(LIMIT)).scalars().all()
    out = []
    for lt in rows:
        sub = " — ".join(x for x in (lt.letter_number or "بدون رقم بعد", DIRECTION_AR.get(lt.direction), lt.external_entity) if x)
        out.append(_item("letter", lt.id, lt.subject, sub, f"/letters/{lt.id}"))
    return out


def _snippet(text: str, q: str, width: int = 80) -> str:
    i = text.lower().find(q.lower())
    if i < 0:
        return text[:width * 2].strip()
    a, b = max(0, i - width), min(len(text), i + len(q) + width)
    return ("…" if a else "") + " ".join(text[a:b].split()) + ("…" if b < len(text) else "")


def _documents(ctx: Ctx, q: str) -> list[dict]:
    db = ctx.db
    pat = like(q)
    ref = q.strip().upper()
    vis = doc_access.visible_filter(ctx)
    meta = db.execute(select(Document).where(vis, Document.status != "disposed", or_(
        Document.doc_code.ilike(pat), Document.title.ilike(pat), Document.verify_ref == ref,
        Document.id.in_(select(ArchiveRecord.document_id).where(ArchiveRecord.archive_number.ilike(pat)))))
        .order_by(Document.created_at.desc()).limit(LIMIT)).scalars().all()
    levels = level_map(db)
    archive_nos = dict(db.execute(select(ArchiveRecord.document_id, ArchiveRecord.archive_number).where(
        ArchiveRecord.document_id.in_([d.id for d in meta]))).all()) if meta else {}
    out = []
    for d in meta:
        lv = levels.get(d.confidentiality_level_id)
        sub = " — ".join(x for x in (d.doc_code, archive_nos.get(d.id), lv.name_ar if lv else None) if x)
        out.append(_item("document", d.id, d.title, sub, f"/documents/{d.id}", matched="metadata"))
    if len(out) >= LIMIT:
        return out
    # content (OCR / extracted text): only documents whose original the caller may open
    seen = {d.id for d in meta}
    cands = db.execute(select(Document, DocumentText.text).join(DocumentText, DocumentText.document_id == Document.id).where(
        vis, Document.status != "disposed", DocumentText.text.ilike(pat), Document.id.notin_(seen) if seen else true())
        .order_by(Document.created_at.desc()).limit(60)).all()
    checked = set()
    for d, text in cands:
        if d.id in checked:
            continue
        checked.add(d.id)
        if not doc_access.evaluate(ctx, d, "view_original", levels).allowed:
            continue
        out.append(_item("document", d.id, d.title, d.doc_code, f"/documents/{d.id}", matched="content",
                         snippet=_snippet(text or "", q)))
        if len(out) >= LIMIT:
            break
    return out


def _comms(ctx: Ctx, q: str) -> list[dict]:
    pat = like(q)
    mine = [Communication.sender_user_id == ctx.uid, Communication.recipient_user_id == ctx.uid]
    if ctx.own_unit_ids:
        mine.append(Communication.recipient_unit_id.in_(ctx.own_unit_ids))
    rows = ctx.db.execute(select(Communication).where(or_(*mine), or_(
        Communication.comm_number.ilike(pat), Communication.subject.ilike(pat)))
        .order_by(Communication.created_at.desc()).limit(LIMIT)).scalars().all()
    return [_item("comm", c.id, c.subject, f"{c.comm_number} — {'مرسلة' if c.sender_user_id == ctx.uid else 'واردة'}",
                  f"/comms/{c.id}") for c in rows]


HANDLERS = {"employees": _employees, "units": _units, "requests": _requests, "tasks": _tasks, "letters": _letters,
            "documents": _documents, "comms": _comms}


@router.get("/search")
def search(ctx: Ctx = Depends(get_ctx), q: str = Query(..., max_length=200), types: str | None = None):
    q = (q or "").strip()
    if len(q) < 2:
        raise Validation("أدخل حرفين على الأقل للبحث")
    wanted = [t.strip() for t in types.split(",") if t.strip()] if types else list(GROUPS)
    unknown = [t for t in wanted if t not in GROUPS]
    if unknown:
        raise Validation("أنواع بحث غير معروفة: " + "، ".join(unknown))
    groups = []
    total = 0
    for t in wanted:
        items = HANDLERS[t](ctx, q)
        if items:
            groups.append({"type": t, "label": GROUPS[t], "items": items, "count": len(items)})
            total += len(items)
    return {"q": q, "groups": groups, "total": total, "limit_per_group": LIMIT}

