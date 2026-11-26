"""«الاعتماد» — the Executive Director's single place for everything that needs his approval before it goes out:
outgoing letters, decisions/reports to be issued, and any other request stage waiting for his approval."""
from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy import select

from ..core.context import Ctx, get_ctx
from ..models import (AddressedEntity, Approval, Correspondent, Document, DocumentType, Letter, Request, RequestDocument,
                      RequestType, Task, TaskAssignee, WorkflowInstanceStage)
from ..services import executive  # noqa: F401  (registers the document_issue hook)
from ..services import outgoing_code as oc
from .common import iso, unit_names, user_names

router = APIRouter(prefix="/executive", tags=["executive"])
KINDS = ("approval", "executive_approval")


@router.get("/approvals")
def approvals(ctx: Ctx = Depends(get_ctx), status: str = "pending", kind: str = "all", size: int = 200):
    db = ctx.db
    q = select(WorkflowInstanceStage, Request).join(Request, Request.id == WorkflowInstanceStage.request_id).where(
        WorkflowInstanceStage.kind.in_(KINDS))
    mine = select(Task.stage_instance_id).join(TaskAssignee, TaskAssignee.task_id == Task.id).where(
        TaskAssignee.user_id == ctx.uid, TaskAssignee.is_active.is_(True))
    if status == "pending":
        q = q.where(WorkflowInstanceStage.status == "active")
        if ctx.full_access:  # the Executive Director sees every executive gate, plus approvals assigned to him
            q = q.where((WorkflowInstanceStage.kind == "executive_approval") | WorkflowInstanceStage.id.in_(mine))
        else:
            q = q.where(WorkflowInstanceStage.id.in_(mine))
    else:
        q = q.where(WorkflowInstanceStage.status.in_(("completed", "returned", "rejected")),
                    WorkflowInstanceStage.id.in_(select(Approval.stage_instance_id).where(Approval.actor_id == ctx.uid)))
    rows = db.execute(q.order_by(WorkflowInstanceStage.started_at.desc()).limit(min(size, 500))).all()
    if not rows:
        return {"items": [], "counts": {"letters": 0, "documents": 0, "other": 0}, "count": 0}
    req_ids = [r.id for _, r in rows]
    letters = {lt.request_id: lt for lt in db.execute(select(Letter).where(Letter.request_id.in_(req_ids))).scalars()}
    rtypes = {t.id: t for t in db.execute(select(RequestType)).scalars()}
    main_docs = dict(db.execute(select(RequestDocument.request_id, RequestDocument.document_id).where(
        RequestDocument.request_id.in_(req_ids), RequestDocument.link_role == "main")).all())
    docs = {d.id: d for d in db.execute(select(Document).where(Document.id.in_(list(main_docs.values())))).scalars()} if main_docs else {}
    dtypes = {t.id: t.name_ar for t in db.execute(select(DocumentType)).scalars()}
    users = user_names(db, [r.owner_user_id for _, r in rows])
    units = unit_names(db, [r.department_id for _, r in rows])
    corr = {c.id: c for c in db.execute(select(Correspondent)).scalars()}
    ents = {e.id: e for e in db.execute(select(AddressedEntity)).scalars()}
    decided = {}
    if status != "pending":
        for a in db.execute(select(Approval).where(Approval.stage_instance_id.in_([st.id for st, _ in rows])).order_by(Approval.created_at)).scalars():
            decided[a.stage_instance_id] = a
    items, counts = [], {"letters": 0, "documents": 0, "other": 0}
    for st, req in rows:
        lt = letters.get(req.id)
        rt = rtypes.get(req.request_type_id)
        doc = docs.get(main_docs.get(req.id))
        k = "letters" if lt and lt.direction == "outgoing" else "documents" if rt and rt.code == "document_issue" else "other"
        counts[k] += 1
        if kind != "all" and k != kind:
            continue
        d = decided.get(st.id)
        it = {"kind": k, "stage_id": st.id, "stage_name": st.name_ar, "stage_status": st.status, "request_id": req.id,
              "request_number": req.request_number, "request_type": rt.name_ar if rt else None, "title": req.title,
              "requested_by": users.get(req.owner_user_id), "department": units.get(req.department_id),
              "submitted_at": iso(st.started_at), "due_at": iso(st.due_at), "priority": req.priority,
              "document_id": doc.id if doc else (lt.document_id if lt else None), "summary": req.description,
              "decision": d.decision if d else None, "decision_comment": d.comment if d else None, "decided_at": iso(d.created_at) if d else None}
        if k == "letters":
            c, e = corr.get(lt.correspondent_id), ents.get(lt.addressed_entity_id)
            it.update(letter_id=lt.id, title=lt.subject, summary=lt.summary, entity=f"{e.code} — {e.name}" if e else lt.external_entity,
                      issuer=f"{c.code} — {c.name}" if c else None, letter_number=lt.letter_number,
                      expected_number=oc.preview(db, c, e) if (c and e and not lt.letter_number) else None, document_id=lt.document_id)
        elif k == "documents" and doc:
            it.update(title=doc.title, doc_code=doc.doc_code, doc_type=dtypes.get(doc.document_type_id), summary=doc.summary)
        items.append(it)
    return {"items": items, "counts": counts, "count": sum(counts.values())}
