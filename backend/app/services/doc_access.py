"""Document access policy — the single source of truth for who may do what with a document.

Factors evaluated: identity, roles + role scope (department), organisational
unit membership, document owner / access manager / registrar, current workflow
participation (active task or active stage only — ends automatically when the
assignment ends), confidentiality level policy + user clearance, explicit grants
(with expiry) and document status. `visible_filter()` mirrors view_metadata in
SQL so listings and search never reveal documents outside the caller's scope.
"""
from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import and_, false, or_, select, true, union

from ..config import settings
from ..core.context import Ctx
from ..models import (ConfidentialityLevel, Document, DocumentAccessGrant, Letter, RequestDocument, Task,
                      TaskAssignee, TaskAttachment, WorkflowInstanceStage, utcnow)

ACTIVE_TASK = ("pending", "assigned", "in_progress", "under_review", "blocked", "returned")


@dataclass
class Decision:
    allowed: bool
    reason: str
    via: str = ""


def _levels(db) -> dict[str, ConfidentialityLevel]:
    return {lv.id: lv for lv in db.execute(select(ConfidentialityLevel)).scalars()}


def participant_request_ids(ctx: Ctx):
    t = select(Task.request_id).join(TaskAssignee, TaskAssignee.task_id == Task.id).where(
        TaskAssignee.user_id == ctx.uid, TaskAssignee.is_active.is_(True), Task.status.in_(ACTIVE_TASK),
        Task.request_id.is_not(None))
    s = select(WorkflowInstanceStage.request_id).where(
        WorkflowInstanceStage.assigned_user_id == ctx.uid, WorkflowInstanceStage.status == "active")
    return union(t, s)


def participant_doc_ids(ctx: Ctx):
    req_ids = participant_request_ids(ctx).subquery()
    a = select(RequestDocument.document_id).where(RequestDocument.request_id.in_(select(req_ids.c[0])))
    b = select(Letter.document_id).where(Letter.request_id.in_(select(req_ids.c[0])))
    c = select(TaskAttachment.document_id).join(Task, Task.id == TaskAttachment.task_id).join(
        TaskAssignee, TaskAssignee.task_id == Task.id).where(
        TaskAssignee.user_id == ctx.uid, TaskAssignee.is_active.is_(True), Task.status.in_(ACTIVE_TASK))
    return union(a, b, c)


def _grant_conditions(ctx: Ctx):
    now = utcnow()
    who = [and_(DocumentAccessGrant.grantee_type == "user", DocumentAccessGrant.grantee_id == ctx.uid)]
    if ctx.own_unit_ids:
        who.append(and_(DocumentAccessGrant.grantee_type == "org_unit", DocumentAccessGrant.grantee_id.in_(ctx.own_unit_ids)))
    if ctx.role_ids:
        who.append(and_(DocumentAccessGrant.grantee_type == "role", DocumentAccessGrant.grantee_id.in_(ctx.role_ids)))
    return [or_(*who), DocumentAccessGrant.revoked_at.is_(None),
            or_(DocumentAccessGrant.starts_at.is_(None), DocumentAccessGrant.starts_at <= now),
            or_(DocumentAccessGrant.expires_at.is_(None), DocumentAccessGrant.expires_at > now)]


def active_grants(ctx: Ctx, doc_id: str) -> list[DocumentAccessGrant]:
    return list(ctx.db.execute(select(DocumentAccessGrant).where(
        DocumentAccessGrant.document_id == doc_id, *_grant_conditions(ctx))).scalars())


def is_participant(ctx: Ctx, doc_id: str) -> bool:
    q = participant_doc_ids(ctx).subquery()
    return ctx.db.execute(select(q.c[0]).where(q.c[0] == doc_id).limit(1)).first() is not None


def evaluate(ctx: Ctx, doc: Document, action: str, levels: dict | None = None) -> Decision:
    if ctx.user is None:
        return Decision(False, "unauthenticated")
    if doc.status == "disposed" and action not in ("view_metadata",):
        return Decision(False, "المستند تم إتلافه وفق سياسة الاحتفاظ")
    levels = levels or _levels(ctx.db)
    lv = levels.get(doc.confidentiality_level_id)
    if lv is None:
        return Decision(False, "مستوى السرية غير معروف")
    uid = ctx.uid
    dept = doc.department_id
    cleared = ctx.clearance_rank >= lv.rank
    is_owner = uid in (doc.owner_user_id, doc.access_manager_user_id)
    is_registrar = uid == doc.created_by
    grants = active_grants(ctx, doc.id)
    granted = set()
    for g in grants:
        granted |= set(g.actions or [])
    participant = None

    def part() -> bool:
        nonlocal participant
        if participant is None:
            participant = is_participant(ctx, doc.id)
        return participant

    def mfa_ok() -> bool:
        if not (lv.require_mfa and settings.mfa_enforce) or ctx.api_client is not None:
            return True
        return bool(ctx.session and ctx.session.mfa_verified_at)

    in_unit = dept is not None and dept in ctx.own_unit_ids

    if ctx.full_access and ctx.api_client is None:
        if action in ("view_original", "download", "print") and not mfa_ok():
            return Decision(False, "يتطلب هذا المستوى من السرية جلسة موثقة بالتحقق بخطوتين", "mfa")
        return Decision(True, "وصول شامل (مدير النظام الأعلى) — مسجّل في سجل التدقيق", "full_access")

    if action == "view_metadata":
        if lv.metadata_visibility == "all" and ctx.can_any_scope("archive.view_metadata"):
            return Decision(True, "metadata visible to all users", "level")
        if lv.metadata_visibility == "department" and in_unit:
            return Decision(True, "member of owning unit", "department")
        if cleared and ctx.can("archive.view_metadata", dept) if dept else (cleared and ctx.units_for("archive.view_metadata") is None):
            return Decision(True, "role scope + clearance", "role")
        if is_owner or is_registrar:
            return Decision(True, "owner / registrar", "owner")
        if granted:
            return Decision(True, "explicit grant", "grant")
        if part():
            return Decision(True, "current workflow participant", "workflow")
        return Decision(False, "خارج نطاق صلاحياتك")

    if action in ("view_original", "download", "print"):
        perm = {"view_original": "archive.view_original", "download": "archive.download", "print": "archive.print"}[action]
        level_allows = {"view_original": True, "download": lv.allow_download, "print": lv.allow_print}[action]
        if not mfa_ok():
            return Decision(False, "يتطلب هذا المستوى من السرية جلسة موثقة بالتحقق بخطوتين", "mfa")
        if action in granted:
            return Decision(True, "explicit grant", "grant")
        if not level_allows:
            return Decision(False, f"سياسة مستوى السرية ({lv.name_ar}) لا تسمح بهذا الإجراء إلا بتصريح صريح")
        if is_owner:
            return Decision(True, "owner / access manager", "owner")
        if action == "view_original" and is_registrar and lv.original_access != "grant":
            return Decision(True, "registrar", "owner")
        if action == "view_original" and part():
            return Decision(True, "current workflow participant", "workflow")
        if lv.original_access == "grant":
            return Decision(False, "يتطلب هذا المستند تصريح وصول صريح")
        if not cleared:
            return Decision(False, "درجة التصريح الأمني لحسابك أقل من درجة سرية المستند")
        has_role = ctx.can(perm, dept) if dept else ctx.units_for(perm) is None
        if not has_role:
            return Decision(False, "لا تملك صلاحية هذا الإجراء في نطاق الإدارة المالكة")
        if lv.original_access == "department" and not in_unit and ctx.units_for(perm) is not None:
            return Decision(False, "المستند مقصور على الإدارة المالكة")
        return Decision(True, "role scope + clearance", "role")

    if action == "manage_access":
        if is_owner:
            return Decision(True, "owner / access manager", "owner")
        if "manage_access" in granted:
            return Decision(True, "explicit grant", "grant")
        if cleared and (ctx.can("access.approve", dept) if dept else ctx.units_for("access.approve") is None):
            return Decision(True, "access approver in scope", "role")
        return Decision(False, "لست مسؤولًا عن صلاحيات هذا المستند")

    simple = {
        "edit_metadata": "archive.edit_metadata", "upload_version": "archive.manage_versions", "archive": "archive.archive",
        "share": "archive.share", "forward": "archive.share", "delete": "archive.delete",
    }
    if action in simple:
        if action in granted:
            return Decision(True, "explicit grant", "grant")
        if action in ("edit_metadata", "upload_version") and (is_owner or (part() and action == "upload_version")):
            return Decision(True, "owner / participant", "owner")
        perm = simple[action]
        if cleared and (ctx.can(perm, dept) if dept else ctx.units_for(perm) is None):
            return Decision(True, "role scope + clearance", "role")
        return Decision(False, "لا تملك صلاحية هذا الإجراء على المستند")
    return Decision(False, "إجراء غير معروف")


def allowed_actions(ctx: Ctx, doc: Document, levels: dict | None = None) -> dict[str, bool]:
    levels = levels or _levels(ctx.db)
    acts = ("view_metadata", "view_original", "download", "print", "edit_metadata", "upload_version",
            "archive", "share", "manage_access", "delete")
    return {a: evaluate(ctx, doc, a, levels).allowed for a in acts}


def visible_filter(ctx: Ctx):
    """SQL condition equivalent to evaluate(..., 'view_metadata')."""
    if ctx.user is None:
        return false()
    if ctx.full_access and ctx.api_client is None:
        return true()
    levels = list(_levels(ctx.db).values())
    conds = []
    all_ids = [lv.id for lv in levels if lv.metadata_visibility == "all"]
    dept_ids = [lv.id for lv in levels if lv.metadata_visibility == "department"]
    cleared = [lv.id for lv in levels if lv.rank <= ctx.clearance_rank]
    if all_ids and ctx.can_any_scope("archive.view_metadata"):
        conds.append(Document.confidentiality_level_id.in_(all_ids))
    if dept_ids and ctx.own_unit_ids:
        conds.append(and_(Document.confidentiality_level_id.in_(dept_ids), Document.department_id.in_(ctx.own_unit_ids)))
    units = ctx.units_for("archive.view_metadata")
    if cleared:
        if units is None:
            conds.append(Document.confidentiality_level_id.in_(cleared))
        elif units:
            conds.append(and_(Document.confidentiality_level_id.in_(cleared), Document.department_id.in_(units)))
    conds.append(Document.owner_user_id == ctx.uid)
    conds.append(Document.access_manager_user_id == ctx.uid)
    conds.append(Document.created_by == ctx.uid)
    conds.append(Document.id.in_(select(DocumentAccessGrant.document_id).where(*_grant_conditions(ctx))))
    pd = participant_doc_ids(ctx).subquery()
    conds.append(Document.id.in_(select(pd.c[0])))
    return or_(*conds)
