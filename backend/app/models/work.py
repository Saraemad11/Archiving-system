"""Requests, tasks and the workflow engine state."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import UniqueConstraint

from .base import Base, Boolean, DateTime, Integer, JSON, Mapped, String, Text, created_at, fk, mapped_column, pk, updated_at

REQUEST_STATUSES = ("draft", "submitted", "in_progress", "pending_closure", "closed", "rejected", "cancelled")


class RequestType(Base):
    __tablename__ = "request_types"
    id: Mapped[str] = pk()
    code: Mapped[str] = mapped_column(String(40), unique=True)
    name_ar: Mapped[str] = mapped_column(String(160))
    name_en: Mapped[str | None] = mapped_column(String(160))
    category: Mapped[str] = mapped_column(String(24), default="administrative")  # letter|review|approval|administrative|procurement|hr|correspondence|internal
    workflow_id: Mapped[str | None] = fk("workflows.id")
    numbering_key: Mapped[str] = mapped_column(String(40), default="REQ")
    closure_rules: Mapped[dict] = mapped_column(JSON, default=dict)
    fields_schema: Mapped[list] = mapped_column(JSON, default=list)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    is_system: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = created_at()


class Request(Base):
    __tablename__ = "requests"
    id: Mapped[str] = pk()
    request_number: Mapped[str] = mapped_column(String(40), unique=True)
    request_type_id: Mapped[str] = fk("request_types.id", nullable=False)
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    owner_user_id: Mapped[str] = fk("users.id", nullable=False)
    department_id: Mapped[str | None] = fk("org_units.id")
    priority: Mapped[str] = mapped_column(String(10), default="normal", index=True)
    deadline: Mapped[datetime | None] = mapped_column(DateTime)
    status: Mapped[str] = mapped_column(String(20), default="draft", index=True)
    confidentiality_level_id: Mapped[str | None] = fk("confidentiality_levels.id")
    custom_fields: Mapped[dict] = mapped_column(JSON, default=dict)
    current_instance_id: Mapped[str | None] = mapped_column(String(26))
    source_entity_type: Mapped[str | None] = mapped_column(String(24))  # letter|leave|external
    source_entity_id: Mapped[str | None] = mapped_column(String(26))
    external_ref: Mapped[str | None] = mapped_column(String(120))
    delay_reason: Mapped[str | None] = mapped_column(Text)
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime)
    closed_by: Mapped[str | None] = mapped_column(String(26))
    created_by: Mapped[str | None] = mapped_column(String(26))
    created_at: Mapped[datetime] = created_at()
    updated_at: Mapped[datetime] = updated_at()


class RequestAssignee(Base):
    __tablename__ = "request_assignees"
    __table_args__ = (UniqueConstraint("request_id", "user_id", "role", name="uq_request_assignees"),)
    id: Mapped[str] = pk()
    request_id: Mapped[str] = fk("requests.id", nullable=False)
    user_id: Mapped[str] = fk("users.id", nullable=False)
    role: Mapped[str] = mapped_column(String(16), default="assignee")  # assignee|watcher|coordinator
    assigned_by: Mapped[str | None] = mapped_column(String(26))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = created_at()


class RequestDocument(Base):
    __tablename__ = "request_documents"
    __table_args__ = (UniqueConstraint("request_id", "document_id", "link_role", name="uq_request_documents"),)
    id: Mapped[str] = pk()
    request_id: Mapped[str] = fk("requests.id", nullable=False)
    document_id: Mapped[str] = fk("documents.id", nullable=False)
    link_role: Mapped[str] = mapped_column(String(20), default="attachment")  # main|attachment|draft|evidence|reference
    linked_by: Mapped[str | None] = mapped_column(String(26))
    created_at: Mapped[datetime] = created_at()


class RequestClosure(Base):
    """Closure history: each close (and later reopen) is kept, never overwritten."""
    __tablename__ = "request_closures"
    id: Mapped[str] = pk()
    request_id: Mapped[str] = fk("requests.id", nullable=False)
    closed_at: Mapped[datetime] = created_at()
    closed_by: Mapped[str] = mapped_column(String(26))
    checklist: Mapped[list] = mapped_column(JSON, default=list)
    note: Mapped[str | None] = mapped_column(Text)
    reopened_at: Mapped[datetime | None] = mapped_column(DateTime)
    reopened_by: Mapped[str | None] = mapped_column(String(26))
    reopen_reason: Mapped[str | None] = mapped_column(Text)
    reopen_actions: Mapped[str | None] = mapped_column(Text)


class Comment(Base):
    __tablename__ = "comments"
    id: Mapped[str] = pk()
    entity_type: Mapped[str] = mapped_column(String(20), index=True)  # request|task|letter|document
    entity_id: Mapped[str] = mapped_column(String(26), index=True)
    request_id: Mapped[str | None] = fk("requests.id")
    parent_id: Mapped[str | None] = fk("comments.id")
    author_id: Mapped[str] = fk("users.id", nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    stage_key: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = created_at()
    edited_at: Mapped[datetime | None] = mapped_column(DateTime)


TASK_STATUSES = ("draft", "pending", "assigned", "in_progress", "under_review", "blocked", "returned", "completed", "cancelled")


class Task(Base):
    __tablename__ = "tasks"
    id: Mapped[str] = pk()
    task_number: Mapped[str] = mapped_column(String(40), unique=True)
    request_id: Mapped[str | None] = fk("requests.id")
    parent_task_id: Mapped[str | None] = fk("tasks.id")
    stage_instance_id: Mapped[str | None] = fk("workflow_instance_stages.id")
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16), default="pending", index=True)
    priority: Mapped[str] = mapped_column(String(10), default="normal")
    department_id: Mapped[str | None] = fk("org_units.id")
    start_at: Mapped[datetime | None] = mapped_column(DateTime)
    due_at: Mapped[datetime | None] = mapped_column(DateTime, index=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime)
    progress: Mapped[int] = mapped_column(Integer, default=0)
    is_required: Mapped[bool] = mapped_column(Boolean, default=True)
    delay_reason: Mapped[str | None] = mapped_column(Text)
    block_reason: Mapped[str | None] = mapped_column(Text)
    escalation_level: Mapped[int] = mapped_column(Integer, default=0)
    last_escalated_at: Mapped[datetime | None] = mapped_column(DateTime)
    reminder_sent_at: Mapped[datetime | None] = mapped_column(DateTime)
    source: Mapped[str] = mapped_column(String(16), default="manual")  # manual|workflow|integration
    created_by: Mapped[str | None] = fk("users.id")
    created_at: Mapped[datetime] = created_at()
    updated_at: Mapped[datetime] = updated_at()


class TaskAssignee(Base):
    __tablename__ = "task_assignees"
    id: Mapped[str] = pk()
    task_id: Mapped[str] = fk("tasks.id", nullable=False)
    user_id: Mapped[str] = fk("users.id", nullable=False)
    role: Mapped[str] = mapped_column(String(16), default="responsible")  # responsible|delegate|reviewer
    delegated_from_user_id: Mapped[str | None] = fk("users.id")
    assigned_by: Mapped[str | None] = mapped_column(String(26))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    assigned_at: Mapped[datetime] = created_at()
    ended_at: Mapped[datetime | None] = mapped_column(DateTime)


class TaskDependency(Base):
    __tablename__ = "task_dependencies"
    __table_args__ = (UniqueConstraint("task_id", "depends_on_id", name="uq_task_dependencies"),)
    id: Mapped[str] = pk()
    task_id: Mapped[str] = fk("tasks.id", nullable=False)
    depends_on_id: Mapped[str] = fk("tasks.id", nullable=False)
    created_at: Mapped[datetime] = created_at()


class TaskAttachment(Base):
    __tablename__ = "task_attachments"
    id: Mapped[str] = pk()
    task_id: Mapped[str] = fk("tasks.id", nullable=False)
    document_id: Mapped[str] = fk("documents.id", nullable=False)
    added_by: Mapped[str | None] = mapped_column(String(26))
    created_at: Mapped[datetime] = created_at()


class ExternalTaskLink(Base):
    """Mapping to a task in an external Task Management system (idempotent sync)."""
    __tablename__ = "external_task_links"
    __table_args__ = (UniqueConstraint("system", "external_id", name="uq_external_task_links"),)
    id: Mapped[str] = pk()
    task_id: Mapped[str] = fk("tasks.id", nullable=False)
    system: Mapped[str] = mapped_column(String(40))
    external_id: Mapped[str] = mapped_column(String(120))
    sync_status: Mapped[str] = mapped_column(String(16), default="linked")
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime)
    created_at: Mapped[datetime] = created_at()


# ----------------------------------------------------------------- workflow --
class Workflow(Base):
    __tablename__ = "workflows"
    id: Mapped[str] = pk()
    code: Mapped[str] = mapped_column(String(60), unique=True)
    name_ar: Mapped[str] = mapped_column(String(190))
    name_en: Mapped[str | None] = mapped_column(String(190))
    description: Mapped[str | None] = mapped_column(Text)
    department_id: Mapped[str | None] = fk("org_units.id")
    active_version_id: Mapped[str | None] = mapped_column(String(26))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_by: Mapped[str | None] = mapped_column(String(26))
    created_at: Mapped[datetime] = created_at()
    updated_at: Mapped[datetime] = updated_at()


class WorkflowVersion(Base):
    """Immutable once published. Running instances keep the version they started on.

    definition = {"steps": [ <stage> | {"parallel": [<stage>, ...], "join": "all"|"any", "key": ...} ]}
    stage = {key, name_ar, name_en, kind, assignee:{mode,...}, sla_hours, condition, rework_to,
             authority_action, required, escalation:{after_hours, to}, actions:[...]}
    """
    __tablename__ = "workflow_versions"
    __table_args__ = (UniqueConstraint("workflow_id", "version_no", name="uq_workflow_versions_no"),)
    id: Mapped[str] = pk()
    workflow_id: Mapped[str] = fk("workflows.id", nullable=False)
    version_no: Mapped[int] = mapped_column(Integer, nullable=False)
    definition: Mapped[dict] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(12), default="draft")  # draft|active|retired
    change_note: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[str | None] = mapped_column(String(26))
    created_at: Mapped[datetime] = created_at()
    published_by: Mapped[str | None] = mapped_column(String(26))
    published_at: Mapped[datetime | None] = mapped_column(DateTime)


class WorkflowInstance(Base):
    __tablename__ = "workflow_instances"
    id: Mapped[str] = pk()
    request_id: Mapped[str] = fk("requests.id", nullable=False)
    workflow_version_id: Mapped[str] = fk("workflow_versions.id", nullable=False)
    status: Mapped[str] = mapped_column(String(12), default="running", index=True)  # running|completed|rejected|cancelled
    current_step: Mapped[int] = mapped_column(Integer, default=0)
    started_at: Mapped[datetime] = created_at()
    completed_at: Mapped[datetime | None] = mapped_column(DateTime)


class WorkflowInstanceStage(Base):
    __tablename__ = "workflow_instance_stages"
    id: Mapped[str] = pk()
    instance_id: Mapped[str] = fk("workflow_instances.id", nullable=False)
    request_id: Mapped[str] = fk("requests.id", nullable=False)
    step_index: Mapped[int] = mapped_column(Integer)
    stage_key: Mapped[str] = mapped_column(String(64))
    iteration: Mapped[int] = mapped_column(Integer, default=1)
    name_ar: Mapped[str] = mapped_column(String(190))
    name_en: Mapped[str | None] = mapped_column(String(190))
    kind: Mapped[str] = mapped_column(String(24))  # task|review|approval|executive_approval|issuance|dispatch|archive
    parallel_group: Mapped[str | None] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16), default="pending", index=True)  # pending|active|completed|skipped|returned|rejected|cancelled
    assigned_user_id: Mapped[str | None] = fk("users.id")
    assigned_unit_id: Mapped[str | None] = fk("org_units.id")
    started_at: Mapped[datetime | None] = mapped_column(DateTime)
    due_at: Mapped[datetime | None] = mapped_column(DateTime)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime)
    expected_hours: Mapped[int | None] = mapped_column(Integer)
    decision: Mapped[str | None] = mapped_column(String(24))
    decision_by: Mapped[str | None] = mapped_column(String(26))
    decision_reason: Mapped[str | None] = mapped_column(Text)
    delay_reason: Mapped[str | None] = mapped_column(Text)
    skip_reason: Mapped[str | None] = mapped_column(String(300))
    escalation_level: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = created_at()


class Approval(Base):
    """Append-only decision record (approval history)."""
    __tablename__ = "approvals"
    id: Mapped[str] = pk()
    request_id: Mapped[str] = fk("requests.id", nullable=False)
    stage_instance_id: Mapped[str | None] = fk("workflow_instance_stages.id")
    kind: Mapped[str] = mapped_column(String(24))  # review|approval|executive_approval|issuance|access|leave
    decision: Mapped[str] = mapped_column(String(24))  # approved|rejected|returned|reviewed|forwarded|clarification_requested|completed
    actor_id: Mapped[str] = fk("users.id", nullable=False)
    authority_id: Mapped[str | None] = fk("authorities.id")
    on_behalf_of: Mapped[str | None] = mapped_column(String(26))
    comment: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = created_at()
