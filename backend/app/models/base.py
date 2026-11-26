"""Declarative base, id generation and shared column helpers.

Every entity uses a 26-char ULID primary key: globally unique, time-sortable and
not enumerable, so the same identifier can be used safely across modules and in
integration contracts. Human-readable numbers (letter numbers, request numbers,
archive numbers) are separate columns produced by the numbering service.
"""
from __future__ import annotations

import os
import time
from datetime import datetime, timezone

from sqlalchemy import JSON, Boolean, DateTime, ForeignKey, Integer, MetaData, String, Text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

_ALPH = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"


def new_id() -> str:
    """Return a ULID (48-bit ms timestamp + 80 random bits, Crockford base32)."""
    n = (int(time.time() * 1000) << 80) | int.from_bytes(os.urandom(10), "big")
    out = []
    for _ in range(26):
        out.append(_ALPH[n & 31])
        n >>= 5
    return "".join(reversed(out))


def utcnow() -> datetime:
    """Naive UTC timestamp (stored consistently on SQLite and PostgreSQL)."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


NAMING = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING)
    type_annotation_map = {dict: JSON, list: JSON}


def pk() -> Mapped[str]:
    return mapped_column(String(26), primary_key=True, default=new_id)


def fk(target: str, nullable: bool = True, index: bool = True, ondelete: str | None = None, use_alter: bool = False,
       fk_name: str | None = None, **kw):
    if kw.get("primary_key"):
        index = False
    return mapped_column(String(26), ForeignKey(target, ondelete=ondelete, use_alter=use_alter, name=fk_name), nullable=nullable,
                         index=index, **kw)


def created_at():
    return mapped_column(DateTime, default=utcnow, nullable=False, index=True)


def updated_at():
    return mapped_column(DateTime, default=utcnow, onupdate=utcnow, nullable=False)


__all__ = [
    "Base", "new_id", "utcnow", "pk", "fk", "created_at", "updated_at",
    "Mapped", "mapped_column", "String", "Text", "Integer", "Boolean", "DateTime", "JSON", "ForeignKey",
]
