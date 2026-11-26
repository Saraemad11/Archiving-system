"""Incoming / outgoing / internal letters, dispatch & delivery, internal communications."""
from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import Date

from .base import Base, Boolean, DateTime, Integer, JSON, Mapped, String, Text, created_at, fk, mapped_column, pk, updated_at

INCOMING_STATUSES = ("registered", "routed", "in_progress", "under_review", "completed", "archived")
OUTGOING_STATUSES = ("draft", "under_review", "returned", "approved", "issued", "dispatched", "delivered", "archived", "cancelled")


class Letter(Base):
    """One table for all directions; direction-specific columns are nullable.

    letter_number is the official registry number (IN-/OUT-/INT- sequences) and is
    distinct from the Document id, the Request number and the Archive number.
    """
    __tablename__ = "letters"
    id: Mapped[str] = pk()
    direction: Mapped[str] = mapped_column(String(10), index=True)  # incoming|outgoing|internal
    letter_number: Mapped[str | None] = mapped_column(String(40), unique=True)  # outgoing gets its number at issuance
    document_id: Mapped[str] = fk("documents.id", nullable=False)
    request_id: Mapped[str | None] = fk("requests.id")
    related_incoming_id: Mapped[str | None] = fk("letters.id")
    subject: Mapped[str] = mapped_column(String(500), nullable=False)
    summary: Mapped[str | None] = mapped_column(Text)
    subject_type: Mapped[str | None] = mapped_column(String(120))  # e.g. طلب إفادة بالرأي
    letter_date: Mapped[date | None] = mapped_column(Date)  # date written on the letter
    registered_at: Mapped[datetime] = created_at()
    issue_date: Mapped[datetime | None] = mapped_column(DateTime)
    # parties
    external_entity: Mapped[str | None] = mapped_column(String(300), index=True)  # sender (incoming) / recipient organisation (outgoing)
    external_ref_number: Mapped[str | None] = mapped_column(String(80))  # the other party's own reference
    external_ref_date: Mapped[date | None] = mapped_column(Date)
    contact_name: Mapped[str | None] = mapped_column(String(190))  # sender person / recipient name
    recipient_type: Mapped[str | None] = mapped_column(String(12))  # internal|external
    recipient_unit_id: Mapped[str | None] = fk("org_units.id")  # for internal letters
    department_id: Mapped[str | None] = fk("org_units.id")  # receiving (incoming) / issuing (outgoing)
    responsible_user_id: Mapped[str | None] = fk("users.id")
    prepared_by: Mapped[str | None] = fk("users.id")
    reviewed_by: Mapped[str | None] = fk("users.id")
    approved_by: Mapped[str | None] = fk("users.id")
    issued_by: Mapped[str | None] = fk("users.id")
    # classification
    document_type_id: Mapped[str] = fk("document_types.id", nullable=False)
    confidentiality_level_id: Mapped[str] = fk("confidentiality_levels.id", nullable=False)
    priority: Mapped[str] = mapped_column(String(10), default="normal")  # low|normal|high|urgent
    deadline: Mapped[date | None] = mapped_column(Date)
    required_action: Mapped[str | None] = mapped_column(Text)
    attachments_count: Mapped[int] = mapped_column(Integer, default=0)
    pages_count: Mapped[int | None] = mapped_column(Integer)
    receipt_method: Mapped[str | None] = mapped_column(String(20))  # incoming: hand|courier|email|post|fax|portal
    receiving_branch: Mapped[str | None] = mapped_column(String(190))
    received_by_user_id: Mapped[str | None] = fk("users.id")
    sending_method: Mapped[str | None] = mapped_column(String(20))  # outgoing planned method
    status: Mapped[str] = mapped_column(String(16), default="registered", index=True)
    archive_status: Mapped[str] = mapped_column(String(16), default="not_archived")  # not_archived|pending|archived
    created_by: Mapped[str | None] = fk("users.id")
    created_at: Mapped[datetime] = created_at()
    updated_at: Mapped[datetime] = updated_at()
    # outgoing code parts (same as the previous archive system): issuer code + sequence + entity code + date
    correspondent_id: Mapped[str | None] = fk("correspondents.id")
    addressed_entity_id: Mapped[str | None] = fk("addressed_entities.id")
    number_latin: Mapped[str | None] = mapped_column(String(60), index=True)  # ASCII form of letter_number (barcode / search)
    folder_id: Mapped[str | None] = fk("archive_folders.id")


class LetterRecipient(Base):
    """Who a letter is addressed/routed to inside the alliance — one row per person (or whole department).

    Forwarding adds a row (forwarded_from_id -> the previous one) and closes the previous one, so the full
    routing history is kept. Each active person row carries a document grant (view + original)."""
    __tablename__ = "letter_recipients"
    id: Mapped[str] = pk()
    letter_id: Mapped[str] = fk("letters.id", nullable=False)
    user_id: Mapped[str | None] = fk("users.id")
    org_unit_id: Mapped[str | None] = fk("org_units.id")
    role: Mapped[str] = mapped_column(String(12), default="to")  # to | cc | follow_up
    status: Mapped[str] = mapped_column(String(12), default="active", index=True)  # active | forwarded | done
    forwarded_from_id: Mapped[str | None] = fk("letter_recipients.id")
    note: Mapped[str | None] = mapped_column(Text)
    routed_by: Mapped[str | None] = fk("users.id")
    routed_at: Mapped[datetime] = created_at()
    read_at: Mapped[datetime | None] = mapped_column(DateTime)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime)


class Correspondent(Base):
    """المُصدِر/الموقّع — the person a letter is issued in the name of. code is the letter prefix (أ، ب، ج ...)."""
    __tablename__ = "correspondents"
    id: Mapped[str] = pk()
    code: Mapped[str] = mapped_column(String(12), unique=True)
    name: Mapped[str] = mapped_column(String(190))
    title: Mapped[str | None] = mapped_column(String(190))
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    user_id: Mapped[str | None] = fk("users.id")
    created_at: Mapped[datetime] = created_at()


ENTITY_CATEGORIES = {"member": "مؤسسات التحالف", "governorate": "المحافظات", "authority": "الهيئات والوزارات"}


class AddressedEntity(Base):
    """الجهة المُخاطَبة — its code is part of the outgoing letter number."""
    __tablename__ = "addressed_entities"
    id: Mapped[str] = pk()
    code: Mapped[str] = mapped_column(String(20), unique=True)
    name: Mapped[str] = mapped_column(String(300))
    category: Mapped[str] = mapped_column(String(16), default="member", index=True)  # member|governorate|authority
    delegate_name: Mapped[str | None] = mapped_column(String(190))
    delegate_title: Mapped[str | None] = mapped_column(String(190))
    senior_name: Mapped[str | None] = mapped_column(String(190))
    senior_title: Mapped[str | None] = mapped_column(String(190))
    notes: Mapped[str | None] = mapped_column(Text)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = created_at()


class ArchiveFolder(Base):
    """المجلد — the archive folder tree every letter/document is filed in."""
    __tablename__ = "archive_folders"
    id: Mapped[str] = pk()
    parent_id: Mapped[str | None] = fk("archive_folders.id")
    name: Mapped[str] = mapped_column(String(190))
    description: Mapped[str | None] = mapped_column(Text)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = created_at()


DISPATCH_STATUSES = ("pending", "prepared", "sent", "awaiting_confirmation", "delivered", "failed", "returned", "cancelled")


class DispatchRecord(Base):
    """One sending attempt. A failed attempt is retried by a new record (attempt_no+1); history is kept."""
    __tablename__ = "dispatch_records"
    id: Mapped[str] = pk()
    letter_id: Mapped[str] = fk("letters.id", nullable=False)
    request_id: Mapped[str | None] = fk("requests.id")
    attempt_no: Mapped[int] = mapped_column(Integer, default=1)
    previous_attempt_id: Mapped[str | None] = fk("dispatch_records.id")
    method: Mapped[str] = mapped_column(String(20))  # internal_system|email|hand|courier|post|other
    recipient_name: Mapped[str | None] = mapped_column(String(190))
    recipient_org: Mapped[str | None] = mapped_column(String(300))
    recipient_type: Mapped[str] = mapped_column(String(12), default="external")
    recipient_email: Mapped[str | None] = mapped_column(String(190))
    recipient_address: Mapped[str | None] = mapped_column(Text)
    courier_name: Mapped[str | None] = mapped_column(String(190))
    tracking_no: Mapped[str | None] = mapped_column(String(120))
    status: Mapped[str] = mapped_column(String(24), default="pending", index=True)
    prepared_by: Mapped[str | None] = fk("users.id")
    sent_by: Mapped[str | None] = fk("users.id")
    sent_at: Mapped[datetime | None] = mapped_column(DateTime)
    failure_reason: Mapped[str | None] = mapped_column(Text)
    notes: Mapped[str | None] = mapped_column(Text)
    provider_message_id: Mapped[str | None] = mapped_column(String(190))
    created_at: Mapped[datetime] = created_at()
    updated_at: Mapped[datetime] = updated_at()


class DeliveryRecord(Base):
    """Proof of delivery, e.g. the recipient's receipt (their incoming number and time)."""
    __tablename__ = "delivery_records"
    id: Mapped[str] = pk()
    dispatch_id: Mapped[str] = fk("dispatch_records.id", nullable=False)
    received_by_name: Mapped[str | None] = mapped_column(String(190))
    received_at: Mapped[datetime | None] = mapped_column(DateTime)
    recipient_reference_no: Mapped[str | None] = mapped_column(String(80))  # recipient's incoming/registry number
    recipient_branch: Mapped[str | None] = mapped_column(String(190))
    evidence_document_id: Mapped[str | None] = fk("documents.id")
    notes: Mapped[str | None] = mapped_column(Text)
    confirmed_by: Mapped[str] = fk("users.id", nullable=False)
    created_at: Mapped[datetime] = created_at()


class Communication(Base):
    """Internal correspondence between employees / departments."""
    __tablename__ = "communications"
    id: Mapped[str] = pk()
    comm_number: Mapped[str] = mapped_column(String(40), unique=True)
    parent_id: Mapped[str | None] = fk("communications.id")  # forward / reply chain
    kind: Mapped[str] = mapped_column(String(12), default="message")  # message|forward|reply
    sender_user_id: Mapped[str] = fk("users.id", nullable=False)
    sender_unit_id: Mapped[str | None] = fk("org_units.id")
    recipient_user_id: Mapped[str | None] = fk("users.id")
    recipient_unit_id: Mapped[str | None] = fk("org_units.id")
    subject: Mapped[str] = mapped_column(String(500))
    body: Mapped[str] = mapped_column(Text)
    priority: Mapped[str] = mapped_column(String(10), default="normal")
    confidentiality_level_id: Mapped[str | None] = fk("confidentiality_levels.id")
    request_id: Mapped[str | None] = fk("requests.id")
    document_id: Mapped[str | None] = fk("documents.id")
    status: Mapped[str] = mapped_column(String(16), default="sent", index=True)  # sent|read|actioned|closed
    via_hierarchy: Mapped[bool] = mapped_column(Boolean, default=False)
    read_at: Mapped[datetime | None] = mapped_column(DateTime)
    created_at: Mapped[datetime] = created_at()
