"""Notifications, activity timeline, audit log, settings, numbering, integration, backups."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import BigInteger, UniqueConstraint

from .base import Base, Boolean, DateTime, Integer, JSON, Mapped, String, Text, created_at, fk, mapped_column, pk, updated_at


class Notification(Base):
    __tablename__ = "notifications"
    id: Mapped[str] = pk()
    user_id: Mapped[str] = fk("users.id", nullable=False)
    event_type: Mapped[str] = mapped_column(String(48), index=True)
    title: Mapped[str] = mapped_column(String(300))
    body: Mapped[str | None] = mapped_column(Text)
    link: Mapped[str | None] = mapped_column(String(300))
    entity_type: Mapped[str | None] = mapped_column(String(24))
    entity_id: Mapped[str | None] = mapped_column(String(26))
    priority: Mapped[str] = mapped_column(String(10), default="normal")
    is_read: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    read_at: Mapped[datetime | None] = mapped_column(DateTime)
    created_at: Mapped[datetime] = created_at()


class NotificationPreference(Base):
    __tablename__ = "notification_preferences"
    __table_args__ = (UniqueConstraint("user_id", "event_type", name="uq_notification_preferences"),)
    id: Mapped[str] = pk()
    user_id: Mapped[str] = fk("users.id", nullable=False)
    event_type: Mapped[str] = mapped_column(String(48))
    in_app: Mapped[bool] = mapped_column(Boolean, default=True)
    email: Mapped[bool] = mapped_column(Boolean, default=False)


class EmailOutbox(Base):
    """Queued e-mails. Sent only when an SMTP provider is configured; otherwise status=not_configured."""
    __tablename__ = "email_outbox"
    id: Mapped[str] = pk()
    to_address: Mapped[str] = mapped_column(String(190))
    subject: Mapped[str] = mapped_column(String(300))
    body: Mapped[str] = mapped_column(Text)
    purpose: Mapped[str] = mapped_column(String(32), default="notification")  # notification|dispatch
    related_id: Mapped[str | None] = mapped_column(String(26))
    status: Mapped[str] = mapped_column(String(20), default="queued", index=True)  # queued|sent|failed|not_configured
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    last_error: Mapped[str | None] = mapped_column(Text)
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime)
    created_at: Mapped[datetime] = created_at()


class ActivityEvent(Base):
    """Operational timeline (what happened to a request/letter/document)."""
    __tablename__ = "activity_events"
    id: Mapped[str] = pk()
    entity_type: Mapped[str] = mapped_column(String(24), index=True)
    entity_id: Mapped[str] = mapped_column(String(26), index=True)
    request_id: Mapped[str | None] = mapped_column(String(26), index=True)
    actor_id: Mapped[str | None] = fk("users.id")
    action: Mapped[str] = mapped_column(String(48), index=True)
    summary: Mapped[str] = mapped_column(String(500))
    old_value: Mapped[dict | None] = mapped_column(JSON)
    new_value: Mapped[dict | None] = mapped_column(JSON)
    reason: Mapped[str | None] = mapped_column(Text)
    stage_key: Mapped[str | None] = mapped_column(String(64))
    task_id: Mapped[str | None] = mapped_column(String(26))
    created_at: Mapped[datetime] = created_at()


class AuditLog(Base):
    """Security audit trail. Append-only (DB triggers block UPDATE/DELETE) and
    hash-chained (each row's hash covers the previous row's hash), so tampering
    is detectable by /audit/verify."""
    __tablename__ = "audit_logs"
    seq: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    id: Mapped[str] = mapped_column(String(26), unique=True)
    actor_user_id: Mapped[str | None] = mapped_column(String(26), index=True)
    actor_label: Mapped[str | None] = mapped_column(String(190))
    action: Mapped[str] = mapped_column(String(64), index=True)
    target_type: Mapped[str | None] = mapped_column(String(32), index=True)
    target_id: Mapped[str | None] = mapped_column(String(64), index=True)
    result: Mapped[str] = mapped_column(String(12), default="success", index=True)  # success|denied|failure
    ip: Mapped[str | None] = mapped_column(String(64))
    user_agent: Mapped[str | None] = mapped_column(String(300))
    session_id: Mapped[str | None] = mapped_column(String(26))
    old_values: Mapped[dict | None] = mapped_column(JSON)
    new_values: Mapped[dict | None] = mapped_column(JSON)
    reason: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = created_at()
    prev_hash: Mapped[str] = mapped_column(String(64))
    hash: Mapped[str] = mapped_column(String(64))


class SecurityEvent(Base):
    __tablename__ = "security_events"
    id: Mapped[str] = pk()
    event_type: Mapped[str] = mapped_column(String(48), index=True)
    severity: Mapped[str] = mapped_column(String(10), default="medium")  # low|medium|high|critical
    user_id: Mapped[str | None] = mapped_column(String(26))
    ip: Mapped[str | None] = mapped_column(String(64))
    details: Mapped[dict] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(12), default="open")  # open|acknowledged|resolved
    resolved_by: Mapped[str | None] = mapped_column(String(26))
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime)
    created_at: Mapped[datetime] = created_at()


class SystemSetting(Base):
    __tablename__ = "system_settings"
    key: Mapped[str] = mapped_column(String(80), primary_key=True)
    value: Mapped[dict | list | str | int | bool | None] = mapped_column(JSON)
    updated_by: Mapped[str | None] = mapped_column(String(26))
    updated_at: Mapped[datetime] = updated_at()


class NumberingSequence(Base):
    """Configurable counters. pattern tokens: {prefix} {year} {dept} {seq}."""
    __tablename__ = "numbering_sequences"
    __table_args__ = (UniqueConstraint("key", "scope_unit_id", "period", name="uq_numbering_sequences_counter"),)
    id: Mapped[str] = pk()
    key: Mapped[str] = mapped_column(String(40), index=True)  # IN, OUT, INT, REQ, TSK, DOC, ARC, ACR, COV, COM, ...
    name_ar: Mapped[str] = mapped_column(String(120))
    prefix: Mapped[str] = mapped_column(String(20))
    pattern: Mapped[str] = mapped_column(String(80), default="{prefix}-{year}-{seq}")
    padding: Mapped[int] = mapped_column(Integer, default=5)
    reset_yearly: Mapped[bool] = mapped_column(Boolean, default=True)
    scope_unit_id: Mapped[str | None] = fk("org_units.id")  # department-based sequences (when approved)
    period: Mapped[str] = mapped_column(String(8), default="all")  # year or "all"
    current_value: Mapped[int] = mapped_column(Integer, default=0)
    is_template: Mapped[bool] = mapped_column(Boolean, default=False)  # template row holds config; counters are per period
    status: Mapped[str] = mapped_column(String(16), default="pending_approval")
    updated_at: Mapped[datetime] = updated_at()


class WebhookSubscription(Base):
    __tablename__ = "webhook_subscriptions"
    id: Mapped[str] = pk()
    name: Mapped[str] = mapped_column(String(160))
    url: Mapped[str] = mapped_column(String(500))
    events: Mapped[list] = mapped_column(JSON, default=list)
    secret_enc: Mapped[str] = mapped_column(Text)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_by: Mapped[str | None] = mapped_column(String(26))
    created_at: Mapped[datetime] = created_at()


class WebhookDelivery(Base):
    """Outbox of domain events for subscribers; retried with backoff."""
    __tablename__ = "webhook_deliveries"
    id: Mapped[str] = pk()
    subscription_id: Mapped[str] = fk("webhook_subscriptions.id", nullable=False)
    event_id: Mapped[str] = mapped_column(String(26), index=True)
    event_type: Mapped[str] = mapped_column(String(48))
    payload: Mapped[dict] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(12), default="pending", index=True)  # pending|delivered|failed|dead
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime, index=True)
    last_status_code: Mapped[int | None] = mapped_column(Integer)
    last_error: Mapped[str | None] = mapped_column(Text)
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime)
    created_at: Mapped[datetime] = created_at()


class IntegrationLog(Base):
    __tablename__ = "integration_logs"
    id: Mapped[str] = pk()
    direction: Mapped[str] = mapped_column(String(8))  # inbound|outbound
    system: Mapped[str] = mapped_column(String(60), index=True)
    operation: Mapped[str] = mapped_column(String(80))
    status: Mapped[str] = mapped_column(String(12))  # ok|error|duplicate|retry
    http_status: Mapped[int | None] = mapped_column(Integer)
    client_id: Mapped[str | None] = mapped_column(String(26))
    idempotency_key: Mapped[str | None] = mapped_column(String(120))
    detail: Mapped[str | None] = mapped_column(Text)
    duration_ms: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = created_at()


class IdempotencyKey(Base):
    __tablename__ = "idempotency_keys"
    __table_args__ = (UniqueConstraint("client_key", "key", name="uq_idempotency_keys"),)
    id: Mapped[str] = pk()
    client_key: Mapped[str] = mapped_column(String(64))  # api client id or user id
    key: Mapped[str] = mapped_column(String(120))
    request_hash: Mapped[str] = mapped_column(String(64))
    status_code: Mapped[int] = mapped_column(Integer)
    response: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = created_at()


class IntegrationConfig(Base):
    """Adapter configuration for external services (email, OCR, task management, e-signature, clamav)."""
    __tablename__ = "integration_configs"
    id: Mapped[str] = pk()
    service: Mapped[str] = mapped_column(String(40), unique=True)
    provider: Mapped[str | None] = mapped_column(String(60))
    is_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    settings: Mapped[dict] = mapped_column(JSON, default=dict)  # non-secret settings; secrets come from env
    status: Mapped[str] = mapped_column(String(20), default="not_configured")
    last_check_at: Mapped[datetime | None] = mapped_column(DateTime)
    last_check_detail: Mapped[str | None] = mapped_column(Text)
    updated_by: Mapped[str | None] = mapped_column(String(26))
    updated_at: Mapped[datetime] = updated_at()


class BackupRecord(Base):
    __tablename__ = "backup_records"
    id: Mapped[str] = pk()
    file_name: Mapped[str] = mapped_column(String(255))
    size: Mapped[int] = mapped_column(BigInteger, default=0)
    sha256: Mapped[str | None] = mapped_column(String(64))
    kind: Mapped[str] = mapped_column(String(12), default="full")
    status: Mapped[str] = mapped_column(String(16), default="completed")  # completed|failed|verified|verify_failed|deleted
    started_by: Mapped[str | None] = mapped_column(String(26))  # null = scheduler
    detail: Mapped[str | None] = mapped_column(Text)
    verified_at: Mapped[datetime | None] = mapped_column(DateTime)
    created_at: Mapped[datetime] = created_at()


class ReportSchedule(Base):
    __tablename__ = "report_schedules"
    id: Mapped[str] = pk()
    report_key: Mapped[str] = mapped_column(String(48))
    owner_user_id: Mapped[str] = fk("users.id", nullable=False)
    frequency: Mapped[str] = mapped_column(String(12))  # daily|weekly|monthly
    filters: Mapped[dict] = mapped_column(JSON, default=dict)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime)
    next_run_at: Mapped[datetime | None] = mapped_column(DateTime)
    created_at: Mapped[datetime] = created_at()
