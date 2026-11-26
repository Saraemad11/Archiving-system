"""Shared API helpers: serialisation, pagination, lookups."""
from __future__ import annotations

from datetime import date, datetime
from typing import Any, Iterable

from fastapi import Query
from sqlalchemy import func, select

from ..models import ConfidentialityLevel, DocumentType, OrgUnit, User


def iso(v):
    if isinstance(v, datetime):
        return v.isoformat(timespec="seconds") + "Z"
    if isinstance(v, date):
        return v.isoformat()
    return v


def row(obj, fields: Iterable[str] | None = None, exclude: Iterable[str] = ()) -> dict[str, Any]:
    if obj is None:
        return None
    cols = fields or [c.key for c in obj.__table__.columns]
    ex = set(exclude)
    return {k: iso(getattr(obj, k)) for k in cols if k not in ex}


class Page:
    def __init__(self, page: int = Query(1, ge=1), size: int = Query(25, ge=1, le=200)):
        self.page, self.size = page, size

    def apply(self, db, stmt):
        total = db.execute(select(func.count()).select_from(stmt.order_by(None).subquery())).scalar() or 0
        items = db.execute(stmt.limit(self.size).offset((self.page - 1) * self.size)).all()
        return items, total

    def wrap(self, items: list, total: int) -> dict:
        return {"items": items, "total": total, "page": self.page, "size": self.size,
                "pages": (total + self.size - 1) // self.size if self.size else 1}


def user_names(db, ids: Iterable[str | None]) -> dict[str, str]:
    ids = {i for i in ids if i}
    if not ids:
        return {}
    return {u.id: u.display_name for u in db.execute(select(User).where(User.id.in_(ids))).scalars()}


def unit_names(db, ids: Iterable[str | None]) -> dict[str, str]:
    ids = {i for i in ids if i}
    if not ids:
        return {}
    return {u.id: u.name_ar for u in db.execute(select(OrgUnit).where(OrgUnit.id.in_(ids))).scalars()}


def level_map(db) -> dict[str, ConfidentialityLevel]:
    return {lv.id: lv for lv in db.execute(select(ConfidentialityLevel)).scalars()}


def level_brief(lv: ConfidentialityLevel | None) -> dict | None:
    if not lv:
        return None
    return {"id": lv.id, "code": lv.code, "name_ar": lv.name_ar, "name_en": lv.name_en, "rank": lv.rank, "color": lv.color}


def type_map(db) -> dict[str, DocumentType]:
    return {t.id: t for t in db.execute(select(DocumentType)).scalars()}


_AR_DIACRITICS = dict.fromkeys(range(0x064B, 0x0653)) | {0x0640: None}  # harakat + tatweel
_AR_VARIANTS = str.maketrans({c: "_" for c in "اأإآةهىي"})  # alef / taa-marbuta / yaa forms match each other


def like(q: str) -> str:
    """LIKE pattern forgiving with Arabic spelling (أ/ا/إ/آ, ة/ه, ى/ي, harakat, tatweel): typed text and OCR text differ."""
    q = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_").strip()
    q = q.translate(_AR_DIACRITICS).translate(_AR_VARIANTS)
    return "%" + q + "%"
