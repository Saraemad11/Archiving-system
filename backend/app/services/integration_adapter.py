"""Pluggable Task Management integration.

Two directions, both versioned (v1) and independent of any vendor:

* Inbound (external system -> EIMS): the REST contract under
  /api/v1/integration/v1/tasks (API-key auth, idempotent upsert keyed by
  ExternalTaskLink(system, external_id), change feed, status updates).
* Outbound (EIMS -> external system): a TaskManagementAdapter. The default
  WebhookTaskAdapter needs no vendor code: it publishes task.created / task.updated
  events into the transactional webhook outbox (signals.emit) and the
  webhook_delivery job signs and delivers them to the subscriber's URL.

Plugging in another Task Management product later does not require rebuilding the
system: subclass TaskManagementAdapter, decorate it with @register_adapter("name"),
import the module once (e.g. from services/jobs.py) and set
IntegrationConfig(service="task_management", provider="name", is_enabled=True).
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import datetime

from sqlalchemy import select

from ..core import signals
from ..models import ExternalTaskLink, IntegrationConfig, Task, TaskAssignee, User

ADAPTERS: dict[str, type["TaskManagementAdapter"]] = {}


def register_adapter(name: str):
    def deco(cls):
        cls.name = name
        ADAPTERS[name] = cls
        return cls
    return deco


def _iso(v: datetime | None) -> str | None:
    return v.isoformat(timespec="seconds") + "Z" if v else None


def task_event_payload(db, t: Task, *, source: str | None = None, system: str | None = None,
                       external_id: str | None = None) -> dict:
    """Stable, JSON-safe representation of a task used by events, the change feed and API responses."""
    rows = db.execute(select(TaskAssignee.user_id, User.username).join(User, User.id == TaskAssignee.user_id).where(
        TaskAssignee.task_id == t.id, TaskAssignee.is_active.is_(True))).all()
    links = db.execute(select(ExternalTaskLink).where(ExternalTaskLink.task_id == t.id)).scalars().all()
    out = {
        "id": t.id, "task_number": t.task_number, "title": t.title, "description": t.description, "status": t.status,
        "priority": t.priority, "progress": t.progress, "request_id": t.request_id, "department_id": t.department_id,
        "parent_task_id": t.parent_task_id, "stage_instance_id": t.stage_instance_id,
        "start_at": _iso(t.start_at), "due_at": _iso(t.due_at), "completed_at": _iso(t.completed_at),
        "assignees": [uid for uid, _ in rows], "assignee_usernames": [u for _, u in rows],
        "source": t.source, "created_at": _iso(t.created_at), "updated_at": _iso(t.updated_at),
        "external": [{"system": lk.system, "external_id": lk.external_id, "sync_status": lk.sync_status,
                      "last_synced_at": _iso(lk.last_synced_at)} for lk in links],
    }
    if source:
        out["change_source"] = source
    if system:
        out["change_origin"] = {"system": system, "external_id": external_id}
    return out


class TaskManagementAdapter(ABC):
    """Outbound contract to an external Task Management system."""

    name = "abstract"

    @abstractmethod
    def push_task(self, db, task: Task, *, event: str = "task.created") -> dict:
        """Announce a new / changed task to the external system."""

    @abstractmethod
    def update_status(self, db, task: Task, status: str, note: str | None = None) -> dict:
        """Tell the external system that a task's status changed in EIMS."""

    @abstractmethod
    def pull_changes(self, db, since: datetime) -> list[dict]:
        """Fetch changes made in the external system since `since` (pull-based adapters)."""

    def describe(self, db) -> dict:
        return {"name": self.name, "direction": "outbound"}


@register_adapter("webhook")
class WebhookTaskAdapter(TaskManagementAdapter):
    """Push-based adapter built on the webhook outbox (no vendor-specific code).

    Changes made in the external system arrive through the inbound REST contract,
    so pull_changes() has nothing to fetch and returns an empty list.
    """

    def push_task(self, db, task: Task, *, event: str = "task.created") -> dict:
        if event not in ("task.created", "task.updated"):
            raise ValueError("unsupported task event")
        event_id = signals.emit(db, event, task_event_payload(db, task, source="eims"))
        return {"event_id": event_id, "event": event, "transport": "webhook_outbox"}

    def update_status(self, db, task: Task, status: str, note: str | None = None) -> dict:
        payload = task_event_payload(db, task, source="eims")
        payload["status"] = status
        payload["status_note"] = note
        event_id = signals.emit(db, "task.updated", payload)
        return {"event_id": event_id, "event": "task.updated", "transport": "webhook_outbox"}

    def pull_changes(self, db, since: datetime) -> list[dict]:
        return []

    def describe(self, db) -> dict:
        return {"name": self.name, "direction": "outbound (webhook) + inbound (REST v1)",
                "events": ["task.created", "task.updated"],
                "inbound": ["PUT /api/v1/integration/v1/tasks/{system}/{external_id}",
                            "GET /api/v1/integration/v1/tasks/changes?since=ISO",
                            "POST /api/v1/integration/v1/tasks/{task_id}/status"]}


def get_adapter(db) -> TaskManagementAdapter:
    cfg = db.execute(select(IntegrationConfig).where(IntegrationConfig.service == "task_management")).scalar_one_or_none()
    name = cfg.provider if cfg and cfg.is_enabled and cfg.provider in ADAPTERS else "webhook"
    return ADAPTERS[name]()
