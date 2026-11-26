"""Internal correspondence between employees and departments (Communication).

Visibility: a communication is visible to its participants (sender, recipient user,
members of the recipient unit) and to holders of comms.view_department whose scope
covers the sender or recipient unit (and whose clearance covers its confidentiality).
`via_hierarchy` is informational: true when the recipient is neither the sender's
direct manager / subordinate nor in the same (or directly linked) unit.
"""
from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import and_, or_, select

from ..core import signals
from ..core.context import Ctx, get_ctx
from ..core.errors import Conflict, Forbidden, NotFound, Validation
from ..core.numbering import next_number
from ..models import (Communication, ConfidentialityLevel, DepartmentRelation, Document, Employee, EmployeePosition,
                      OrgRelation, OrgUnit, Request, User, utcnow)
from ..models.org import HIERARCHICAL_RELATIONS
from ..services import doc_access
from ..services.requests import can_view_request
from .common import Page, iso, level_brief, level_map, like, unit_names, user_names

router = APIRouter(prefix="/comms", tags=["communications"])

PRIORITIES = ("low", "normal", "high", "urgent")
OPEN = ("sent", "read", "actioned")


# ------------------------------------------------------------------ helpers --
def _employee_units(db, emp: Employee | None) -> set[str]:
    if not emp:
        return set()
    out = {emp.primary_org_unit_id} if emp.primary_org_unit_id else set()
    today = date.today()
    for uid in db.execute(select(EmployeePosition.org_unit_id).where(
            EmployeePosition.employee_id == emp.id, EmployeePosition.start_date <= today,
            or_(EmployeePosition.end_date.is_(None), EmployeePosition.end_date >= today))).scalars():
        out.add(uid)
    return out


def _direct_units(ctx: Ctx, a: str, b: str) -> bool:
    """Same unit, parent/child, or an active 'direct' department relation."""
    if a == b:
        return True
    org = ctx.org
    if org.parent.get(a) == b or org.parent.get(b) == a:
        return True
    return ctx.db.execute(select(DepartmentRelation.id).where(
        DepartmentRelation.status == "active", DepartmentRelation.communication_mode == "direct",
        or_(and_(DepartmentRelation.unit_a_id == a, DepartmentRelation.unit_b_id == b),
            and_(DepartmentRelation.unit_a_id == b, DepartmentRelation.unit_b_id == a)))).first() is not None


def compute_via_hierarchy(ctx: Ctx, recipient_user: User | None, recipient_unit_id: str | None) -> bool:
    db = ctx.db
    sender_emp = ctx.employee
    sender_units = set(ctx.own_unit_ids)
    if recipient_user is not None:
        remp = db.get(Employee, recipient_user.employee_id) if recipient_user.employee_id else None
        if sender_emp and remp:
            linked = db.execute(select(OrgRelation.id).where(
                OrgRelation.status == "active", OrgRelation.relation_type.in_(HIERARCHICAL_RELATIONS),
                or_(and_(OrgRelation.party_a_id == sender_emp.id, OrgRelation.party_b_id == remp.id),
                    and_(OrgRelation.party_a_id == remp.id, OrgRelation.party_b_id == sender_emp.id)))).first()
            if linked:
                return False
            runits = _employee_units(db, remp)
            if sender_units & runits:
                return False
            # unit manager <-> member of that unit
            if any(ctx.org.manager.get(u) == remp.id for u in sender_units):
                return False
            if any(ctx.org.manager.get(u) == sender_emp.id for u in runits):
                return False
        return True
    if recipient_unit_id:
        return not any(_direct_units(ctx, u, recipient_unit_id) for u in sender_units)
    return True


def _units_view(ctx: Ctx) -> set[str] | None | bool:
    """Units where the caller may follow department correspondence (None = all, False = none)."""
    if not ctx.can_any_scope("comms.view_department"):
        return False
    return ctx.units_for("comms.view_department")


def _is_participant(ctx: Ctx, c: Communication) -> bool:
    return ctx.uid in (c.sender_user_id, c.recipient_user_id) or (
        c.recipient_unit_id is not None and c.recipient_unit_id in ctx.own_unit_ids)


def _is_recipient(ctx: Ctx, c: Communication) -> bool:
    return c.recipient_user_id == ctx.uid or (c.recipient_unit_id is not None and c.recipient_unit_id in ctx.own_unit_ids)


def _can_view(ctx: Ctx, c: Communication, levels: dict) -> bool:
    if _is_participant(ctx, c):
        return True
    units = _units_view(ctx)
    if units is False:
        return False
    lv = levels.get(c.confidentiality_level_id) if c.confidentiality_level_id else None
    if lv is not None and lv.rank > ctx.clearance_rank:
        return False
    if units is None:
        return True
    return bool({c.sender_unit_id, c.recipient_unit_id} & units)


def _visible_filter(ctx: Ctx):
    conds = [Communication.sender_user_id == ctx.uid, Communication.recipient_user_id == ctx.uid]
    if ctx.own_unit_ids:
        conds.append(Communication.recipient_unit_id.in_(ctx.own_unit_ids))
    units = _units_view(ctx)
    if units is not False:
        cleared = select(ConfidentialityLevel.id).where(ConfidentialityLevel.rank <= ctx.clearance_rank)
        lvl_ok = or_(Communication.confidentiality_level_id.is_(None), Communication.confidentiality_level_id.in_(cleared))
        if units is None:
            conds.append(lvl_ok)
        elif units:
            conds.append(and_(lvl_ok, or_(Communication.sender_unit_id.in_(units), Communication.recipient_unit_id.in_(units))))
    return or_(*conds)


def _load(ctx: Ctx, cid: str) -> Communication:
    c = ctx.db.get(Communication, cid)
    if not c or not _can_view(ctx, c, level_map(ctx.db)):
        if c:
            ctx.deny("comms:view", "communication", cid)
        raise NotFound()
    return c


def _brief(ctx: Ctx, items: list[Communication]) -> list[dict]:
    db = ctx.db
    levels = level_map(db)
    users = user_names(db, [c.sender_user_id for c in items] + [c.recipient_user_id for c in items])
    units = unit_names(db, [c.sender_unit_id for c in items] + [c.recipient_unit_id for c in items])
    req_ids = {c.request_id for c in items if c.request_id}
    doc_ids = {c.document_id for c in items if c.document_id}
    reqs = {r.id: r for r in db.execute(select(Request).where(Request.id.in_(req_ids))).scalars()} if req_ids else {}
    docs = {d.id: d for d in db.execute(select(Document).where(Document.id.in_(doc_ids))).scalars()} if doc_ids else {}
    out = []
    for c in items:
        rq = reqs.get(c.request_id)
        dc = docs.get(c.document_id)
        out.append({
            "id": c.id, "comm_number": c.comm_number, "kind": c.kind, "parent_id": c.parent_id,
            "subject": c.subject, "priority": c.priority, "status": c.status, "via_hierarchy": c.via_hierarchy,
            "sender": {"id": c.sender_user_id, "name": users.get(c.sender_user_id)},
            "sender_unit": {"id": c.sender_unit_id, "name": units.get(c.sender_unit_id)} if c.sender_unit_id else None,
            "recipient_user": {"id": c.recipient_user_id, "name": users.get(c.recipient_user_id)} if c.recipient_user_id else None,
            "recipient_unit": {"id": c.recipient_unit_id, "name": units.get(c.recipient_unit_id)} if c.recipient_unit_id else None,
            "confidentiality": level_brief(levels.get(c.confidentiality_level_id)) if c.confidentiality_level_id else None,
            "request": {"id": rq.id, "request_number": rq.request_number, "title": rq.title}
            if rq and can_view_request(ctx, rq) else None,
            "document": {"id": dc.id, "doc_code": dc.doc_code, "title": dc.title}
            if dc and doc_access.evaluate(ctx, dc, "view_metadata", levels).allowed else None,
            "is_read": c.read_at is not None, "read_at": iso(c.read_at), "created_at": iso(c.created_at),
            "is_mine": c.sender_user_id == ctx.uid, "is_recipient": _is_recipient(ctx, c),
        })
    return out


def _detail(ctx: Ctx, c: Communication) -> dict:
    d = _brief(ctx, [c])[0]
    d["body"] = c.body
    return d


def _check_recipients(ctx: Ctx, recipient_user_id: str | None, recipient_unit_id: str | None,
                      level: ConfidentialityLevel | None) -> User | None:
    db = ctx.db
    if not recipient_user_id and not recipient_unit_id:
        raise Validation("حدد المستلم (موظف أو إدارة)")
    ruser = None
    if recipient_user_id:
        ruser = db.get(User, recipient_user_id)
        if not ruser or ruser.status != "active" or ruser.is_service_account:
            raise Validation("المستلم غير موجود أو حسابه غير نشط")
        if level is not None:
            rclear = db.get(ConfidentialityLevel, ruser.clearance_level_id) if ruser.clearance_level_id else None
            if (rclear.rank if rclear else 2) < level.rank:
                raise Validation("درجة التصريح الأمني للمستلم أقل من درجة سرية المراسلة")
    if recipient_unit_id and not db.get(OrgUnit, recipient_unit_id):
        raise Validation("الإدارة المستلمة غير موجودة")
    return ruser


def _notify(ctx: Ctx, c: Communication, title: str) -> None:
    from ..services.workflow import _unit_manager_users
    targets = [c.recipient_user_id]
    if c.recipient_unit_id:
        targets += _unit_manager_users(ctx.db, ctx.org, c.recipient_unit_id)
    signals.notify(ctx.db, targets, "comms.received", title, c.subject, link=f"/comms/{c.id}",
                   entity_type="communication", entity_id=c.id, priority="high" if c.priority in ("high", "urgent") else "normal",
                   exclude=ctx.uid)


# ---------------------------------------------------------------- endpoints --
class CommIn(BaseModel):
    recipient_user_id: str | None = None
    recipient_unit_id: str | None = None
    subject: str = Field(min_length=1, max_length=500)
    body: str = Field(min_length=1, max_length=50000)
    priority: str = "normal"
    confidentiality_level_id: str | None = None
    request_id: str | None = None
    document_id: str | None = None
    parent_id: str | None = None  # reply to an existing communication


@router.post("")
def send(body: CommIn, ctx: Ctx = Depends(get_ctx)):
    ctx.require("comms.send")
    db = ctx.db
    if body.priority not in PRIORITIES:
        raise Validation("الأولوية غير صالحة")
    level = None
    if body.confidentiality_level_id:
        level = db.get(ConfidentialityLevel, body.confidentiality_level_id)
        if not level:
            raise Validation("درجة السرية غير صالحة")
        if level.rank > ctx.clearance_rank:
            raise Forbidden("لا يمكنك إرسال مراسلة بدرجة سرية أعلى من تصريحك")
    ruser = _check_recipients(ctx, body.recipient_user_id, body.recipient_unit_id, level)
    if body.request_id:
        rq = db.get(Request, body.request_id)
        if not rq or not can_view_request(ctx, rq):
            raise Validation("الطلب المرتبط غير موجود أو خارج نطاق صلاحياتك")
    if body.document_id:
        dc = db.get(Document, body.document_id)
        if not dc or not doc_access.evaluate(ctx, dc, "view_metadata").allowed:
            raise Validation("المستند المرتبط غير موجود أو خارج نطاق صلاحياتك")
    parent = None
    if body.parent_id:
        parent = db.get(Communication, body.parent_id)
        if not parent or not _is_participant(ctx, parent):
            raise Validation("المراسلة الأصلية غير موجودة أو لست طرفًا فيها")
        if parent.status == "closed":
            raise Conflict("المراسلة الأصلية مغلقة")
    c = Communication(comm_number=next_number(db, "COM"), parent_id=parent.id if parent else None,
                      kind="reply" if parent else "message", sender_user_id=ctx.uid,
                      sender_unit_id=ctx.employee.primary_org_unit_id if ctx.employee else None,
                      recipient_user_id=body.recipient_user_id, recipient_unit_id=body.recipient_unit_id,
                      subject=body.subject.strip(), body=body.body, priority=body.priority,
                      confidentiality_level_id=level.id if level else None, request_id=body.request_id,
                      document_id=body.document_id, status="sent",
                      via_hierarchy=compute_via_hierarchy(ctx, ruser, body.recipient_unit_id))
    db.add(c)
    db.flush()
    signals.activity(db, "communication", c.id, "sent", f"إرسال المراسلة الداخلية {c.comm_number}", ctx.uid,
                     request_id=c.request_id)
    if c.request_id:
        signals.activity(db, "request", c.request_id, "communication_sent", f"مراسلة داخلية مرتبطة {c.comm_number}", ctx.uid,
                         request_id=c.request_id)
    _notify(ctx, c, f"مراسلة داخلية جديدة {c.comm_number}")
    ctx.audit("comms.send", "communication", c.id, new={
        "number": c.comm_number, "to_user": c.recipient_user_id, "to_unit": c.recipient_unit_id, "kind": c.kind,
        "via_hierarchy": c.via_hierarchy, "request": c.request_id, "document": c.document_id})
    ctx.commit()
    return _detail(ctx, c)


def _list(ctx: Ctx, page: Page, stmt, q: str | None, status: str | None):
    if q:
        pat = like(q)
        stmt = stmt.where(or_(Communication.subject.ilike(pat), Communication.comm_number.ilike(pat)))
    if status:
        stmt = stmt.where(Communication.status == status)
    rows, total = page.apply(ctx.db, stmt.order_by(Communication.created_at.desc(), Communication.id.desc()))
    return page.wrap(_brief(ctx, [r[0] for r in rows]), total)


@router.get("/inbox")
def inbox(ctx: Ctx = Depends(get_ctx), page: Page = Depends(), q: str | None = None, status: str | None = None,
          unread: bool = False):
    conds = [Communication.recipient_user_id == ctx.uid]
    if ctx.own_unit_ids:
        conds.append(Communication.recipient_unit_id.in_(ctx.own_unit_ids))
    stmt = select(Communication).where(or_(*conds))
    if unread:
        stmt = stmt.where(Communication.read_at.is_(None))
    return _list(ctx, page, stmt, q, status)


@router.get("/sent")
def sent(ctx: Ctx = Depends(get_ctx), page: Page = Depends(), q: str | None = None, status: str | None = None):
    return _list(ctx, page, select(Communication).where(Communication.sender_user_id == ctx.uid), q, status)


@router.get("/department")
def department(ctx: Ctx = Depends(get_ctx), page: Page = Depends(), q: str | None = None, status: str | None = None,
               unit_id: str | None = None):
    ctx.require("comms.view_department")
    stmt = select(Communication).where(_visible_filter(ctx))
    if unit_id:
        units = ctx.units_for("comms.view_department")
        if units is not None and unit_id not in units:
            raise Forbidden("الإدارة خارج نطاق صلاحياتك")
        stmt = stmt.where(or_(Communication.sender_unit_id == unit_id, Communication.recipient_unit_id == unit_id))
    return _list(ctx, page, stmt, q, status)


@router.get("/{cid}")
def thread(cid: str, ctx: Ctx = Depends(get_ctx)):
    db = ctx.db
    c = _load(ctx, cid)
    # parent chain (oldest first); forwarding a message shares its history with the new recipient
    chain: list[Communication] = []
    seen = {c.id}
    cur = db.get(Communication, c.parent_id) if c.parent_id else None
    while cur is not None and cur.id not in seen and len(chain) < 50:
        chain.append(cur)
        seen.add(cur.id)
        cur = db.get(Communication, cur.parent_id) if cur.parent_id else None
    chain.reverse()
    levels = level_map(db)
    children = [x for x in db.execute(select(Communication).where(Communication.parent_id == c.id)
                                      .order_by(Communication.created_at)).scalars() if _can_view(ctx, x, levels)]
    out = _detail(ctx, c)
    out["thread"] = [_detail(ctx, x) for x in chain]
    out["replies"] = _brief(ctx, children)
    out["can"] = {"read": _is_recipient(ctx, c) and c.read_at is None,
                  "forward": _is_participant(ctx, c) and ctx.can_any_scope("comms.send"),
                  "reply": _is_participant(ctx, c) and c.status != "closed" and ctx.can_any_scope("comms.send"),
                  "close": _is_participant(ctx, c) and c.status != "closed"}
    return out


@router.post("/{cid}/read")
def mark_read(cid: str, ctx: Ctx = Depends(get_ctx)):
    c = _load(ctx, cid)
    if not _is_recipient(ctx, c):
        raise Forbidden("يمكن للمستلم فقط تعليم المراسلة كمقروءة")
    from ..models import Notification
    for n in ctx.db.execute(select(Notification).where(Notification.user_id == ctx.uid, Notification.entity_id == c.id,
                                                       Notification.is_read.is_(False))).scalars():
        n.is_read, n.read_at = True, utcnow()  # opening the message clears its bell notification
    if c.read_at is None:
        c.read_at = utcnow()
        if c.status == "sent":
            c.status = "read"
        ctx.audit("comms.read", "communication", c.id)
    ctx.commit()
    return {"ok": True, "status": c.status, "read_at": iso(c.read_at)}


class ForwardIn(BaseModel):
    recipient_user_id: str | None = None
    recipient_unit_id: str | None = None
    note: str | None = Field(default=None, max_length=20000)
    priority: str | None = None


@router.post("/{cid}/forward")
def forward(cid: str, body: ForwardIn, ctx: Ctx = Depends(get_ctx)):
    ctx.require("comms.send")
    db = ctx.db
    c = _load(ctx, cid)
    if not _is_participant(ctx, c):
        raise Forbidden("يمكن لأطراف المراسلة فقط تحويلها")
    level = db.get(ConfidentialityLevel, c.confidentiality_level_id) if c.confidentiality_level_id else None
    ruser = _check_recipients(ctx, body.recipient_user_id, body.recipient_unit_id, level)
    prio = body.priority or c.priority
    if prio not in PRIORITIES:
        raise Validation("الأولوية غير صالحة")
    f = Communication(comm_number=next_number(db, "COM"), parent_id=c.id, kind="forward", sender_user_id=ctx.uid,
                      sender_unit_id=ctx.employee.primary_org_unit_id if ctx.employee else None,
                      recipient_user_id=body.recipient_user_id, recipient_unit_id=body.recipient_unit_id,
                      subject=("تحويل: " + c.subject)[:500], body=body.note or f"تحويل المراسلة {c.comm_number}",
                      priority=prio, confidentiality_level_id=c.confidentiality_level_id, request_id=c.request_id,
                      document_id=c.document_id, status="sent",
                      via_hierarchy=compute_via_hierarchy(ctx, ruser, body.recipient_unit_id))
    db.add(f)
    db.flush()
    if c.status in ("sent", "read") and _is_recipient(ctx, c):
        c.status = "actioned"
    signals.activity(db, "communication", c.id, "forwarded", f"تحويل المراسلة {c.comm_number} بالمراسلة {f.comm_number}", ctx.uid,
                     request_id=c.request_id)
    _notify(ctx, f, f"مراسلة محوّلة {f.comm_number}")
    ctx.audit("comms.forward", "communication", c.id, new={"forward_id": f.id, "number": f.comm_number,
                                                           "to_user": f.recipient_user_id, "to_unit": f.recipient_unit_id})
    ctx.commit()
    return _detail(ctx, f)


class CloseIn(BaseModel):
    note: str | None = Field(default=None, max_length=2000)


@router.post("/{cid}/close")
def close(cid: str, body: CloseIn | None = None, ctx: Ctx = Depends(get_ctx)):
    c = _load(ctx, cid)
    if not _is_participant(ctx, c):
        raise Forbidden("يمكن لأطراف المراسلة فقط إغلاقها")
    if c.status == "closed":
        raise Conflict("المراسلة مغلقة بالفعل")
    old = c.status
    c.status = "closed"
    signals.activity(ctx.db, "communication", c.id, "closed", f"إغلاق المراسلة {c.comm_number}", ctx.uid,
                     request_id=c.request_id, reason=body.note if body else None)
    ctx.audit("comms.close", "communication", c.id, old={"status": old}, new={"status": "closed"},
              reason=body.note if body else None)
    ctx.commit()
    return {"ok": True, "status": c.status}
