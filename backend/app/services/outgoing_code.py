"""Outgoing letter code, built exactly like the previous archive system:

    <issuer code><sequence> - <addressed entity code> - <issue date>      e.g.  ب99-هـ50-260908

The issuer (المُصدِر) and the addressed entity (الجهة المُخاطَبة) are chosen on the form; the
sequence is a concurrency-safe counter (per issuer by default); the date part is the issue date.
`latin()` gives the ASCII form used for the barcode and for search.
"""
from __future__ import annotations

import re
from datetime import date

from sqlalchemy import select, update

from ..models import AddressedEntity, Correspondent, NumberingSequence
from .settings_reader import setting

_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")
_LATIN = {"ا": "A", "أ": "A", "إ": "A", "آ": "A", "ب": "B", "ت": "T", "ث": "TH", "ج": "J", "ح": "HH", "خ": "KH", "د": "D",
          "ذ": "DH", "ر": "R", "ز": "Z", "س": "S", "ش": "SH", "ص": "SS", "ض": "DD", "ط": "TT", "ظ": "ZZ", "ع": "E", "غ": "GH",
          "ف": "F", "ق": "Q", "ك": "K", "ل": "L", "م": "M", "ن": "N", "ه": "H", "ة": "H", "و": "W", "ي": "Y", "ى": "Y", "ئ": "Y", "ؤ": "W", "ء": "A"}


def normalize(text: str | None) -> str:
    """Canonical form for comparing codes typed in different ways (Arabic/Latin digits, هـ/ه, spaces, dashes)."""
    if not text:
        return ""
    t = text.translate(_DIGITS).replace("ـ", "").replace("–", "-").replace("—", "-")
    return re.sub(r"\s+", "", t)


def latin(text: str | None) -> str:
    out = []
    for ch in normalize(text):
        out.append(_LATIN.get(ch, ch if ch.isascii() else ""))
    return "".join(out).upper()


def _seq_key(db, corr: Correspondent) -> str:
    return f"OUTC:{corr.id}" if setting(db, "outgoing_code_sequence") != "global" else "OUTC"


def _counter(db, key: str) -> NumberingSequence:
    row = db.execute(select(NumberingSequence).where(NumberingSequence.key == key, NumberingSequence.is_template.is_(False),
                                                     NumberingSequence.period == "all")).scalar_one_or_none()
    if row is None:
        row = NumberingSequence(key=key, name_ar="تسلسل الصادر", prefix="", pattern="{seq}", padding=0, reset_yearly=False,
                                period="all", current_value=0, is_template=False)
        db.add(row)
        db.flush()
    return row


def next_seq_preview(db, corr: Correspondent) -> int:
    cur = db.execute(select(NumberingSequence.current_value).where(
        NumberingSequence.key == _seq_key(db, corr), NumberingSequence.is_template.is_(False),
        NumberingSequence.period == "all")).scalar()
    return int(cur or 0) + 1


def set_next_seq(db, corr: Correspondent, next_value: int) -> None:
    """Continue numbering from where the previous system stopped."""
    row = _counter(db, _seq_key(db, corr))
    row.current_value = max(0, int(next_value) - 1)
    db.flush()


def _take_seq(db, corr: Correspondent) -> int:
    key = _seq_key(db, corr)
    _counter(db, key)
    stmt = (update(NumberingSequence)
            .where(NumberingSequence.key == key, NumberingSequence.is_template.is_(False), NumberingSequence.period == "all")
            .values(current_value=NumberingSequence.current_value + 1).returning(NumberingSequence.current_value))
    return int(db.execute(stmt).scalar())


def date_part(db, on: date) -> str:
    return on.strftime("%Y%m%d" if setting(db, "outgoing_code_date_format") == "YYYYMMDD" else "%y%m%d")


def compose(db, corr: Correspondent, entity: AddressedEntity, on: date, seq: int) -> str:
    sep = setting(db, "outgoing_code_separator") or "-"
    return sep.join([f"{corr.code.strip()}{seq}", entity.code.strip(), date_part(db, on)])


def preview(db, corr: Correspondent, entity: AddressedEntity, on: date | None = None) -> str:
    return compose(db, corr, entity, on or date.today(), next_seq_preview(db, corr))


def allocate(db, corr: Correspondent, entity: AddressedEntity, on: date | None = None) -> str:
    return compose(db, corr, entity, on or date.today(), _take_seq(db, corr))
