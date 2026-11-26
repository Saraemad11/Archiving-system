"""Secure archive: documents, versions, encrypted files, access control, covers."""
from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import BigInteger, Date, UniqueConstraint

from .base import Base, Boolean, DateTime, Integer, JSON, Mapped, String, Text, created_at, fk, mapped_column, pk, updated_at


class ConfidentialityLevel(Base):
    """Classification with its own access policy.

    metadata_visibility: who may even see that the document exists
        all         -> any authenticated user
        department  -> owning department, cleared roles, grants, participants
        restricted  -> owner, access manager, explicit grants, current participants only
    original_access: who may open the original
        role        -> anyone with archive.view_original in scope and enough clearance
        department  -> owning department members with archive.view_original, grants, participants
        grant       -> explicit grant / owner / access manager / current participant only
    """
    __tablename__ = "confidentiality_levels"
    id: Mapped[str] = pk()
    code: Mapped[str] = mapped_column(String(32), unique=True)
    name_ar: Mapped[str] = mapped_column(String(80))
    name_en: Mapped[str] = mapped_column(String(80))
    rank: Mapped[int] = mapped_column(Integer, nullable=False)  # 1 public .. higher = more sensitive
    color: Mapped[str] = mapped_column(String(16), default="#64748b")
    metadata_visibility: Mapped[str] = mapped_column(String(16), default="all")
    original_access: Mapped[str] = mapped_column(String(16), default="role")
    watermark: Mapped[bool] = mapped_column(Boolean, default=False)
    allow_download: Mapped[bool] = mapped_column(Boolean, default=True)
    allow_print: Mapped[bool] = mapped_column(Boolean, default=True)
    require_mfa: Mapped[bool] = mapped_column(Boolean, default=False)
    cover_shows_subject: Mapped[bool] = mapped_column(Boolean, default=True)
    description: Mapped[str | None] = mapped_column(Text)
    is_system: Mapped[bool] = mapped_column(Boolean, default=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)


class DocumentCategory(Base):
    __tablename__ = "document_categories"
    id: Mapped[str] = pk()
    parent_id: Mapped[str | None] = fk("document_categories.id")
    code: Mapped[str] = mapped_column(String(40), unique=True)
    name_ar: Mapped[str] = mapped_column(String(120))
    name_en: Mapped[str | None] = mapped_column(String(120))


class RetentionPolicy(Base):
    __tablename__ = "retention_policies"
    id: Mapped[str] = pk()
    code: Mapped[str] = mapped_column(String(40), unique=True)
    name_ar: Mapped[str] = mapped_column(String(160))
    retain_years: Mapped[int | None] = mapped_column(Integer)  # null = permanent
    after_action: Mapped[str] = mapped_column(String(24), default="review")  # review|keep_permanently|dispose_with_approval
    description: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16), default="pending_approval")  # institution must approve


class DocumentType(Base):
    __tablename__ = "document_types"
    id: Mapped[str] = pk()
    code: Mapped[str] = mapped_column(String(40), unique=True)
    name_ar: Mapped[str] = mapped_column(String(120))
    name_en: Mapped[str | None] = mapped_column(String(120))
    category_id: Mapped[str | None] = fk("document_categories.id")
    default_confidentiality_id: Mapped[str | None] = fk("confidentiality_levels.id")
    retention_policy_id: Mapped[str | None] = fk("retention_policies.id")
    fields_schema: Mapped[list] = mapped_column(JSON, default=list)  # [{key,label_ar,label_en,type,required,options}]
    requires_cover: Mapped[bool] = mapped_column(Boolean, default=True)
    applies_to: Mapped[list] = mapped_column(JSON, default=list)  # ["incoming","outgoing","internal","hr","general"]
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    is_system: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = created_at()


class StoredFile(Base):
    """Encrypted blob in private storage. Never served by URL; only via authorised endpoints."""
    __tablename__ = "stored_files"
    id: Mapped[str] = pk()
    storage_key: Mapped[str] = mapped_column(String(80), unique=True)
    original_name: Mapped[str] = mapped_column(String(255))
    mime: Mapped[str] = mapped_column(String(120))
    size: Mapped[int] = mapped_column(BigInteger)
    sha256: Mapped[str] = mapped_column(String(64), index=True)
    enc_alg: Mapped[str] = mapped_column(String(24), default="AES-256-GCM")
    wrapped_key: Mapped[str | None] = mapped_column(Text)  # data key wrapped with the master key (null after crypto-shred)
    key_id: Mapped[str] = mapped_column(String(32), default="k1")
    scan_status: Mapped[str] = mapped_column(String(16), default="pending")  # clean|suspicious|infected|rejected|pending
    scan_detail: Mapped[str | None] = mapped_column(Text)
    page_count: Mapped[int | None] = mapped_column(Integer)
    created_by: Mapped[str | None] = mapped_column(String(26))
    created_at: Mapped[datetime] = created_at()
    shredded_at: Mapped[datetime | None] = mapped_column(DateTime)


class Document(Base):
    __tablename__ = "documents"
    id: Mapped[str] = pk()
    doc_code: Mapped[str] = mapped_column(String(40), unique=True, nullable=False)  # human reference + barcode value
    verify_ref: Mapped[str] = mapped_column(String(32), unique=True, nullable=False)  # opaque QR reference (grants nothing)
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    summary: Mapped[str | None] = mapped_column(Text)
    document_type_id: Mapped[str] = fk("document_types.id", nullable=False)
    category_id: Mapped[str | None] = fk("document_categories.id")
    folder_id: Mapped[str | None] = fk("archive_folders.id")
    confidentiality_level_id: Mapped[str] = fk("confidentiality_levels.id", nullable=False)
    department_id: Mapped[str | None] = fk("org_units.id")
    owner_user_id: Mapped[str | None] = fk("users.id")
    access_manager_user_id: Mapped[str | None] = fk("users.id")
    source: Mapped[str] = mapped_column(String(16), default="general", index=True)  # incoming|outgoing|internal|hr|general
    status: Mapped[str] = mapped_column(String(16), default="draft", index=True)  # draft|registered|under_review|official|archived|disposed
    doc_date: Mapped[date | None] = mapped_column(Date)
    page_count: Mapped[int | None] = mapped_column(Integer)
    current_version_id: Mapped[str | None] = mapped_column(String(26))
    official_version_id: Mapped[str | None] = mapped_column(String(26))
    is_locked: Mapped[bool] = mapped_column(Boolean, default=False)
    legal_hold: Mapped[bool] = mapped_column(Boolean, default=False)
    metadata_fields: Mapped[dict] = mapped_column(JSON, default=dict)
    retention_policy_id: Mapped[str | None] = fk("retention_policies.id")
    created_by: Mapped[str | None] = fk("users.id")
    created_at: Mapped[datetime] = created_at()
    updated_at: Mapped[datetime] = updated_at()
    disposed_at: Mapped[datetime | None] = mapped_column(DateTime)


class DocumentVersion(Base):
    __tablename__ = "document_versions"
    __table_args__ = (UniqueConstraint("document_id", "version_no", name="uq_document_versions_no"),)
    id: Mapped[str] = pk()
    document_id: Mapped[str] = fk("documents.id", nullable=False)
    version_no: Mapped[int] = mapped_column(Integer, nullable=False)
    file_id: Mapped[str] = fk("stored_files.id", nullable=False)
    uploaded_by: Mapped[str | None] = fk("users.id")
    uploaded_at: Mapped[datetime] = created_at()
    change_description: Mapped[str | None] = mapped_column(Text)
    review_status: Mapped[str] = mapped_column(String(16), default="pending")  # pending|reviewed|returned
    approval_status: Mapped[str] = mapped_column(String(16), default="none")  # none|approved|rejected
    is_official: Mapped[bool] = mapped_column(Boolean, default=False)
    is_draft: Mapped[bool] = mapped_column(Boolean, default=True)


class DocumentText(Base):
    """Extracted/OCR text for search. Returned only to users allowed to view the original."""
    __tablename__ = "document_texts"
    version_id: Mapped[str] = fk("document_versions.id", primary_key=True)
    document_id: Mapped[str] = fk("documents.id", nullable=False)
    text: Mapped[str] = mapped_column(Text)
    method: Mapped[str] = mapped_column(String(16), default="pdf_text")  # pdf_text|ocr
    created_at: Mapped[datetime] = created_at()


class DocumentRelationship(Base):
    __tablename__ = "document_relationships"
    id: Mapped[str] = pk()
    from_document_id: Mapped[str] = fk("documents.id", nullable=False)
    to_document_id: Mapped[str] = fk("documents.id", nullable=False)
    relation_type: Mapped[str] = mapped_column(String(24))  # reply_to|attachment_of|supersedes|related|annex|delivery_evidence
    created_by: Mapped[str | None] = mapped_column(String(26))
    created_at: Mapped[datetime] = created_at()


DOC_ACTIONS = (
    "view_metadata", "view_original", "download", "print", "edit_metadata", "upload_version",
    "share", "forward", "approve", "issue", "archive", "delete", "manage_access",
)


class DocumentAccessGrant(Base):
    """Explicit, optionally time-limited permission on one document."""
    __tablename__ = "document_access_grants"
    id: Mapped[str] = pk()
    document_id: Mapped[str] = fk("documents.id", nullable=False)
    grantee_type: Mapped[str] = mapped_column(String(12))  # user|org_unit|role
    grantee_id: Mapped[str] = mapped_column(String(26), index=True)
    actions: Mapped[list] = mapped_column(JSON, default=list)
    starts_at: Mapped[datetime | None] = mapped_column(DateTime)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime, index=True)
    source: Mapped[str] = mapped_column(String(20), default="manual")  # manual|access_request|owner|policy
    source_id: Mapped[str | None] = mapped_column(String(26))
    granted_by: Mapped[str | None] = mapped_column(String(26))
    granted_at: Mapped[datetime] = created_at()
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime)
    revoked_by: Mapped[str | None] = mapped_column(String(26))
    revoke_reason: Mapped[str | None] = mapped_column(Text)
    expiry_notified: Mapped[bool] = mapped_column(Boolean, default=False)


class AccessRequest(Base):
    __tablename__ = "access_requests"
    id: Mapped[str] = pk()
    request_no: Mapped[str] = mapped_column(String(40), unique=True)
    requester_id: Mapped[str] = fk("users.id", nullable=False)
    document_id: Mapped[str] = fk("documents.id", nullable=False)
    actions: Mapped[list] = mapped_column(JSON, default=list)
    reason: Mapped[str] = mapped_column(Text)
    business_purpose: Mapped[str | None] = mapped_column(Text)
    duration_hours: Mapped[int | None] = mapped_column(Integer)  # null = permanent (needs explicit approval)
    status: Mapped[str] = mapped_column(String(20), default="pending", index=True)  # pending|info_requested|approved|rejected|cancelled|expired|revoked
    reviewer_user_id: Mapped[str | None] = fk("users.id")
    decided_by: Mapped[str | None] = mapped_column(String(26))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime)
    decision_reason: Mapped[str | None] = mapped_column(Text)
    info_note: Mapped[str | None] = mapped_column(Text)
    escalation_level: Mapped[int] = mapped_column(Integer, default=0)
    escalated_at: Mapped[datetime | None] = mapped_column(DateTime)
    grant_id: Mapped[str | None] = mapped_column(String(26))
    created_at: Mapped[datetime] = created_at()
    updated_at: Mapped[datetime] = updated_at()


class ArchiveRecord(Base):
    __tablename__ = "archive_records"
    id: Mapped[str] = pk()
    archive_number: Mapped[str] = mapped_column(String(40), unique=True)
    document_id: Mapped[str] = fk("documents.id", nullable=False, unique=True)
    archived_by: Mapped[str] = fk("users.id", nullable=False)
    archived_at: Mapped[datetime] = created_at()
    physical_location: Mapped[str | None] = mapped_column(String(190))
    retention_policy_id: Mapped[str | None] = fk("retention_policies.id")
    retention_until: Mapped[date | None] = mapped_column(Date)
    completeness: Mapped[dict] = mapped_column(JSON, default=dict)
    notes: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16), default="archived")  # archived|legal_hold|disposed


class CoverTemplate(Base):
    __tablename__ = "cover_templates"
    id: Mapped[str] = pk()
    name: Mapped[str] = mapped_column(String(120))
    is_default: Mapped[bool] = mapped_column(Boolean, default=False)
    config: Mapped[dict] = mapped_column(JSON, default=dict)
    updated_by: Mapped[str | None] = mapped_column(String(26))
    updated_at: Mapped[datetime] = updated_at()


class CoverLetter(Base):
    """Outer cover sheet: identification metadata only, never the original content."""
    __tablename__ = "cover_letters"
    id: Mapped[str] = pk()
    cover_no: Mapped[str] = mapped_column(String(40), unique=True)
    document_id: Mapped[str] = fk("documents.id", nullable=False)
    letter_id: Mapped[str | None] = fk("letters.id")
    template_id: Mapped[str | None] = fk("cover_templates.id")
    snapshot: Mapped[dict] = mapped_column(JSON, default=dict)
    revision: Mapped[int] = mapped_column(Integer, default=1)
    generated_by: Mapped[str] = fk("users.id", nullable=False)
    generated_at: Mapped[datetime] = created_at()
    print_count: Mapped[int] = mapped_column(Integer, default=0)


class FileAccessToken(Base):
    """Single-use, short-lived token for download/print after an authorisation check."""
    __tablename__ = "file_access_tokens"
    id: Mapped[str] = pk()
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    user_id: Mapped[str] = fk("users.id", nullable=False)
    version_id: Mapped[str] = fk("document_versions.id", nullable=False)
    purpose: Mapped[str] = mapped_column(String(12))  # download|print
    expires_at: Mapped[datetime] = mapped_column(DateTime)
    used_at: Mapped[datetime | None] = mapped_column(DateTime)
    ip: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = created_at()
