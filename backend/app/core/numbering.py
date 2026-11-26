"""Concurrency-safe document numbering.

Template rows (is_template=True) hold the configuration per key; counters are
separate rows per (key, scope unit, period). The increment is a single
UPDATE ... RETURNING inside the caller's transaction, and every number column
also has a UNIQUE constraint, so duplicates are impossible even under load.
"""
from __future__ import annotations

from datetime import date

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError

from ..models import NumberingSequence, OrgUnit

DEFAULT_SEQUENCES = {
    # key: (name_ar, prefix, pattern, padding, reset_yearly)
    "IN": ("الوارد", "IN", "{prefix}-{year}-{seq}", 5, True),
    "OUT": ("الصادر", "OUT", "{prefix}-{year}-{seq}", 5, True),
    "INT": ("الخطابات الداخلية", "INT", "{prefix}-{year}-{seq}", 5, True),
    "DOC": ("معرّف المستند المقروء", "DOC", "{prefix}-{year}-{seq}", 6, True),
    "ARC": ("رقم الأرشيف", "ARC", "{prefix}-{year}-{seq}", 6, True),
    "REQ": ("الطلبات", "REQ", "{prefix}-{year}-{seq}", 5, True),
    "TSK": ("المهام", "TSK", "{prefix}-{year}-{seq}", 6, True),
    "ACR": ("طلبات الوصول", "ACR", "{prefix}-{year}-{seq}", 5, True),
    "COV": ("الأغلفة الخارجية", "COV", "{prefix}-{year}-{seq}", 6, True),
    "COM": ("المراسلات الداخلية", "COM", "{prefix}-{year}-{seq}", 5, True),
    "HR": ("طلبات الموارد البشرية", "HR", "{prefix}-{year}-{seq}", 5, True),
    "EMP": ("الرقم الوظيفي", "EMP", "{prefix}-{seq}", 4, False),
}


def _template(db, key: str) -> NumberingSequence:
    tpl = db.execute(select(NumberingSequence).where(NumberingSequence.key == key, NumberingSequence.is_template.is_(True))).scalar_one_or_none()
    if tpl is None:
        name, prefix, pattern, pad, reset = DEFAULT_SEQUENCES.get(key, (key, key, "{prefix}-{year}-{seq}", 5, True))
        tpl = NumberingSequence(key=key, name_ar=name, prefix=prefix, pattern=pattern, padding=pad,
                                reset_yearly=reset, is_template=True, period="template")
        db.add(tpl)
        db.flush()
    return tpl


def next_number(db, key: str, unit_id: str | None = None, on: date | None = None) -> str:
    tpl = _template(db, key)
    on = on or date.today()
    period = str(on.year) if tpl.reset_yearly else "all"
    scope = unit_id if (unit_id and "{dept}" in tpl.pattern) else None
    for _ in range(3):
        stmt = (update(NumberingSequence)
                .where(NumberingSequence.key == key, NumberingSequence.is_template.is_(False),
                       NumberingSequence.period == period,
                       NumberingSequence.scope_unit_id.is_(None) if scope is None else NumberingSequence.scope_unit_id == scope)
                .values(current_value=NumberingSequence.current_value + 1)
                .returning(NumberingSequence.current_value))
        val = db.execute(stmt).scalar()
        if val is not None:
            break
        try:
            with db.begin_nested():
                db.add(NumberingSequence(key=key, name_ar=tpl.name_ar, prefix=tpl.prefix, pattern=tpl.pattern,
                                         padding=tpl.padding, reset_yearly=tpl.reset_yearly, scope_unit_id=scope,
                                         period=period, current_value=0, is_template=False, status=tpl.status))
        except IntegrityError:
            pass  # created concurrently; retry the update
    else:  # pragma: no cover
        raise RuntimeError("numbering failed")
    dept = ""
    if scope:
        u = db.get(OrgUnit, scope)
        dept = (u.code or "") if u else ""
    return tpl.pattern.format(prefix=tpl.prefix, year=on.year, dept=dept, seq=str(val).zfill(tpl.padding))
