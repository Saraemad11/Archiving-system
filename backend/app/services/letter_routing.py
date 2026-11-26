"""Routing letters to people inside the alliance: per-user incoming boxes, forwarding with history.

A recipient row gives that person a document grant (metadata + original + print) on the letter and its
attachments — nobody else in the organisation sees it unless the normal access policy already allows it.
Forwarding closes the current row and opens new ones (forwarded_from_id), so the chain is always visible.
"""
from __future__ import annotations

from sqlalchemy import select

from ..core import signals
from ..core.context import Ctx
from ..core.errors import Forbidden, Validation
from ..models import Document, DocumentAccessGrant, DocumentRelationship, Letter, LetterRecipient, OrgUnit, User, utcnow

GRANT_ACTIONS = ["view_metadata", "view_original", "print"]
ROLES = {"to": "موجّه إليه", "cc": "للعلم", "follow_up": "مسؤول المتابعة"}


def _doc_ids(db, letter: Letter) -> list[str]:
    ids = [letter.document_id]
    ids += list(db.execute(select(DocumentRelationship.from_document_id).where(
        DocumentRelationship.to_document_id == letter.document_id, DocumentRelationship.relation_type == "attachment_of")).scalars())
    return ids


def _grant(db, ctx: Ctx, letter: Letter, user_id: str, rec_id: str) -> None:
    for did in _doc_ids(db, letter):
        db.add(DocumentAccessGrant(document_id=did, grantee_type="user", grantee_id=user_id, actions=list(GRANT_ACTIONS),
                                   source="letter_routing", source_id=rec_id, granted_by=ctx.uid))


def route(db, ctx: Ctx, letter: Letter, user_ids: list[str], *, role: str = "to", note: str | None = None,
          org_unit_id: str | None = None, forwarded_from: LetterRecipient | None = None) -> list[LetterRecipient]:
    if role not in ROLES:
        raise Validation("نوع التوجيه غير صالح")
    rows: list[LetterRecipient] = []
    seen = set()
    for uid in user_ids:
        if not uid or uid in seen:
            continue
        seen.add(uid)
        u = db.get(User, uid)
        if not u or u.status != "active":
            raise Validation("أحد المستلمين غير موجود أو غير نشط")
        r = LetterRecipient(letter_id=letter.id, user_id=uid, role=role, note=note, routed_by=ctx.uid,
                            forwarded_from_id=forwarded_from.id if forwarded_from else None)
        db.add(r)
        db.flush()
        _grant(db, ctx, letter, uid, r.id)
        rows.append(r)
    if org_unit_id:
        if not db.get(OrgUnit, org_unit_id):
            raise Validation("الإدارة غير موجودة")
        r = LetterRecipient(letter_id=letter.id, org_unit_id=org_unit_id, role=role, note=note, routed_by=ctx.uid,
                            forwarded_from_id=forwarded_from.id if forwarded_from else None)
        db.add(r)
        db.flush()
        rows.append(r)
    who = ctx.user.display_name if ctx.user else ""
    verb = "حُوِّل إليك" if forwarded_from else "وُجِّه إليك"
    kind = {"incoming": "خطاب وارد", "outgoing": "خطاب صادر", "internal": "خطاب داخلي"}.get(letter.direction, "خطاب")
    signals.notify(db, [r.user_id for r in rows if r.user_id], "letter.incoming",
                   f"{kind} {verb}: {letter.letter_number or ''} — {letter.subject}"[:300],
                   (f"من {who}" + (f": {note}" if note else ""))[:500], link=f"/letters/{letter.id}", entity_type="letter",
                   entity_id=letter.id, priority="high" if letter.priority in ("high", "urgent") else "normal", exclude=ctx.uid)
    names = ", ".join(db.get(User, r.user_id).display_name for r in rows if r.user_id)
    if rows:
        signals.activity(db, "letter", letter.id, "forwarded" if forwarded_from else "routed",
                         f"{'تحويل' if forwarded_from else 'توجيه'} الخطاب إلى: {names or 'الإدارة'}" + (f" — {note}" if note else ""),
                         ctx.uid, request_id=letter.request_id)
        ctx.audit("letter.forward" if forwarded_from else "letter.route", "letter", letter.id,
                  new={"to": [r.user_id or r.org_unit_id for r in rows], "role": role, "note": note})
    return rows


def active_row(db, letter_id: str, user_id: str) -> LetterRecipient | None:
    return db.execute(select(LetterRecipient).where(LetterRecipient.letter_id == letter_id, LetterRecipient.user_id == user_id,
                                                    LetterRecipient.status == "active").order_by(LetterRecipient.routed_at.desc())).scalars().first()


def can_route(ctx: Ctx, letter: Letter) -> bool:
    """Registry staff, the person responsible for the letter, its current recipients, full access."""
    if ctx.full_access or letter.responsible_user_id == ctx.uid or letter.created_by == ctx.uid:
        return True
    if ctx.can_any_scope("letters.incoming.create" if letter.direction == "incoming" else "letters.dispatch"):
        return True
    return active_row(ctx.db, letter.id, ctx.uid) is not None


def forward(db, ctx: Ctx, letter: Letter, user_ids: list[str], note: str | None, role: str = "to") -> list[LetterRecipient]:
    if not can_route(ctx, letter):
        raise Forbidden("لا يمكنك تحويل هذا الخطاب")
    mine = active_row(db, letter.id, ctx.uid)
    rows = route(db, ctx, letter, user_ids, role=role, note=note, forwarded_from=mine)
    if mine and role == "to":
        mine.status, mine.closed_at = "forwarded", utcnow()
    return rows


def history(db, letter_id: str) -> list[dict]:
    rows = db.execute(select(LetterRecipient).where(LetterRecipient.letter_id == letter_id).order_by(LetterRecipient.routed_at)).scalars().all()
    ids = {r.user_id for r in rows} | {r.routed_by for r in rows}
    names = {u.id: u.display_name for u in db.execute(select(User).where(User.id.in_([i for i in ids if i]))).scalars()}
    units = {u.id: u.name_ar for u in db.execute(select(OrgUnit).where(OrgUnit.id.in_([r.org_unit_id for r in rows if r.org_unit_id]))).scalars()}
    from ..api.common import iso
    return [{"id": r.id, "user_id": r.user_id, "user": names.get(r.user_id), "unit": units.get(r.org_unit_id), "role": r.role,
             "role_label": ROLES.get(r.role, r.role), "status": r.status, "note": r.note, "routed_by": names.get(r.routed_by),
             "routed_at": iso(r.routed_at), "read_at": iso(r.read_at), "closed_at": iso(r.closed_at),
             "forwarded_from_id": r.forwarded_from_id} for r in rows]
