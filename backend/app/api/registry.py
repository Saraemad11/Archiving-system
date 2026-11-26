"""Correspondence registry lists, kept exactly as in the previous archive system:

* المُصدِرون (رموز الصادر)      — issuer code (أ/ب/ج ...), name, title
* الجهات المُخاطَبة              — code, name, category (مؤسسات التحالف / المحافظات / الهيئات والوزارات), contacts
* المجلدات                       — the archive folder tree
* التصنيفات                      — flat list (stored as document categories)

Reading is open to anyone who can see letters or the archive; changing needs registry.manage.
"""
from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from ..core.context import Ctx, get_ctx
from ..core.errors import Conflict, NotFound, Validation
from ..models import AddressedEntity, ArchiveFolder, Correspondent, Document, DocumentCategory, Letter
from ..models.correspondence import ENTITY_CATEGORIES
from ..services import outgoing_code as oc
from .common import row

router = APIRouter(prefix="/registry", tags=["registry"])


def _can_read(ctx: Ctx) -> None:
    if not any(ctx.can_any_scope(p) for p in ("letters.outgoing.view", "letters.incoming.view", "letters.outgoing.create",
                                     "letters.prepare_draft", "archive.view_metadata", "registry.manage")):
        ctx.require("letters.outgoing.view")


# ------------------------------------------------------------------ issuers
class CorrespondentIn(BaseModel):
    code: str = Field(min_length=1, max_length=12)
    name: str = Field(min_length=1, max_length=190)
    title: str | None = Field(None, max_length=190)
    sort_order: int = 0
    is_active: bool = True
    next_seq: int | None = Field(None, ge=1)


def _corr_out(db, c: Correspondent, counts: dict) -> dict:
    d = row(c)
    d["next_seq"] = oc.next_seq_preview(db, c)
    d["letters_count"] = counts.get(c.id, 0)
    return d


@router.get("/correspondents")
def list_correspondents(ctx: Ctx = Depends(get_ctx), active: bool | None = None):
    _can_read(ctx)
    stmt = select(Correspondent).order_by(Correspondent.sort_order, Correspondent.code)
    if active is not None:
        stmt = stmt.where(Correspondent.is_active.is_(active))
    counts = dict(ctx.db.execute(select(Letter.correspondent_id, func.count()).group_by(Letter.correspondent_id)).all())
    return [_corr_out(ctx.db, c, counts) for c in ctx.db.execute(stmt).scalars()]


@router.post("/correspondents")
def create_correspondent(body: CorrespondentIn, ctx: Ctx = Depends(get_ctx)):
    ctx.require("registry.manage")
    code = body.code.strip()
    if ctx.db.execute(select(Correspondent).where(Correspondent.code == code)).first():
        raise Conflict("هذا الرمز مستخدم لمُصدِر آخر")
    c = Correspondent(code=code, name=body.name.strip(), title=(body.title or "").strip() or None,
                      sort_order=body.sort_order, is_active=body.is_active)
    ctx.db.add(c)
    ctx.db.flush()
    if body.next_seq:
        oc.set_next_seq(ctx.db, c, body.next_seq)
    ctx.audit("registry.correspondent.create", "correspondent", c.id, new=body.model_dump())
    ctx.commit()
    return _corr_out(ctx.db, c, {})


@router.patch("/correspondents/{cid}")
def update_correspondent(cid: str, body: CorrespondentIn, ctx: Ctx = Depends(get_ctx)):
    ctx.require("registry.manage")
    c = ctx.db.get(Correspondent, cid)
    if not c:
        raise NotFound()
    old = row(c)
    code = body.code.strip()
    if code != c.code and ctx.db.execute(select(Correspondent).where(Correspondent.code == code)).first():
        raise Conflict("هذا الرمز مستخدم لمُصدِر آخر")
    c.code, c.name, c.title = code, body.name.strip(), (body.title or "").strip() or None
    c.sort_order, c.is_active = body.sort_order, body.is_active
    if body.next_seq:
        oc.set_next_seq(ctx.db, c, body.next_seq)
    ctx.audit("registry.correspondent.update", "correspondent", c.id, old=old, new=body.model_dump())
    ctx.commit()
    return _corr_out(ctx.db, c, {})


@router.delete("/correspondents/{cid}")
def delete_correspondent(cid: str, ctx: Ctx = Depends(get_ctx)):
    ctx.require("registry.manage")
    c = ctx.db.get(Correspondent, cid)
    if not c:
        raise NotFound()
    if ctx.db.execute(select(Letter.id).where(Letter.correspondent_id == c.id)).first():
        c.is_active = False  # used on letters: keep for history
        ctx.audit("registry.correspondent.deactivate", "correspondent", c.id)
        ctx.commit()
        return {"ok": True, "deactivated": True}
    ctx.audit("registry.correspondent.delete", "correspondent", c.id, old=row(c))
    ctx.db.delete(c)
    ctx.commit()
    return {"ok": True}


# ------------------------------------------------------------------ addressed entities
class EntityIn(BaseModel):
    code: str = Field(min_length=1, max_length=20)
    name: str = Field(min_length=1, max_length=300)
    category: str = "member"
    delegate_name: str | None = None
    delegate_title: str | None = None
    senior_name: str | None = None
    senior_title: str | None = None
    notes: str | None = None
    sort_order: int = 0
    is_active: bool = True


@router.get("/entity-categories")
def entity_categories(ctx: Ctx = Depends(get_ctx)):
    return [{"key": k, "label": v} for k, v in ENTITY_CATEGORIES.items()]


@router.get("/entities")
def list_entities(ctx: Ctx = Depends(get_ctx), category: str | None = None, q: str | None = None, active: bool | None = None):
    _can_read(ctx)
    stmt = select(AddressedEntity).order_by(AddressedEntity.category, AddressedEntity.sort_order, AddressedEntity.code)
    if category:
        stmt = stmt.where(AddressedEntity.category == category)
    if active is not None:
        stmt = stmt.where(AddressedEntity.is_active.is_(active))
    if q:
        p = f"%{q.strip()}%"
        stmt = stmt.where(AddressedEntity.name.ilike(p) | AddressedEntity.code.ilike(p))
    counts = dict(ctx.db.execute(select(Letter.addressed_entity_id, func.count()).group_by(Letter.addressed_entity_id)).all())
    out = []
    for e in ctx.db.execute(stmt).scalars():
        d = row(e)
        d["letters_count"] = counts.get(e.id, 0)
        d["category_label"] = ENTITY_CATEGORIES.get(e.category, e.category)
        out.append(d)
    return out


def _apply_entity(e: AddressedEntity, body: EntityIn) -> None:
    if body.category not in ENTITY_CATEGORIES:
        raise Validation("فئة الجهة غير صحيحة")
    for k, v in body.model_dump().items():
        setattr(e, k, v.strip() if isinstance(v, str) else v)


@router.post("/entities")
def create_entity(body: EntityIn, ctx: Ctx = Depends(get_ctx)):
    ctx.require("registry.manage")
    if ctx.db.execute(select(AddressedEntity).where(AddressedEntity.code == body.code.strip())).first():
        raise Conflict("الكود مستخدم لجهة أخرى")
    e = AddressedEntity()
    _apply_entity(e, body)
    ctx.db.add(e)
    ctx.db.flush()
    ctx.audit("registry.entity.create", "addressed_entity", e.id, new=body.model_dump())
    ctx.commit()
    return row(e)


@router.patch("/entities/{eid}")
def update_entity(eid: str, body: EntityIn, ctx: Ctx = Depends(get_ctx)):
    ctx.require("registry.manage")
    e = ctx.db.get(AddressedEntity, eid)
    if not e:
        raise NotFound()
    if body.code.strip() != e.code and ctx.db.execute(select(AddressedEntity).where(AddressedEntity.code == body.code.strip())).first():
        raise Conflict("الكود مستخدم لجهة أخرى")
    old = row(e)
    _apply_entity(e, body)
    ctx.audit("registry.entity.update", "addressed_entity", e.id, old=old, new=body.model_dump())
    ctx.commit()
    return row(e)


@router.delete("/entities/{eid}")
def delete_entity(eid: str, ctx: Ctx = Depends(get_ctx)):
    ctx.require("registry.manage")
    e = ctx.db.get(AddressedEntity, eid)
    if not e:
        raise NotFound()
    if ctx.db.execute(select(Letter.id).where(Letter.addressed_entity_id == e.id)).first():
        e.is_active = False
        ctx.audit("registry.entity.deactivate", "addressed_entity", e.id)
        ctx.commit()
        return {"ok": True, "deactivated": True}
    ctx.audit("registry.entity.delete", "addressed_entity", e.id, old=row(e))
    ctx.db.delete(e)
    ctx.commit()
    return {"ok": True}


# ------------------------------------------------------------------ folders
class FolderIn(BaseModel):
    name: str = Field(min_length=1, max_length=190)
    parent_id: str | None = None
    description: str | None = None
    sort_order: int = 0


@router.get("/folders")
def list_folders(ctx: Ctx = Depends(get_ctx)):
    _can_read(ctx)
    counts = dict(ctx.db.execute(select(Document.folder_id, func.count()).group_by(Document.folder_id)).all())
    rows = ctx.db.execute(select(ArchiveFolder).order_by(ArchiveFolder.sort_order, ArchiveFolder.name)).scalars().all()
    return [dict(row(f), documents_count=counts.get(f.id, 0)) for f in rows]


@router.post("/folders")
def create_folder(body: FolderIn, ctx: Ctx = Depends(get_ctx)):
    ctx.require("registry.manage")
    if body.parent_id and not ctx.db.get(ArchiveFolder, body.parent_id):
        raise Validation("المجلد الأب غير موجود")
    f = ArchiveFolder(**body.model_dump())
    ctx.db.add(f)
    ctx.db.flush()
    ctx.audit("registry.folder.create", "archive_folder", f.id, new=body.model_dump())
    ctx.commit()
    return row(f)


@router.patch("/folders/{fid}")
def update_folder(fid: str, body: FolderIn, ctx: Ctx = Depends(get_ctx)):
    ctx.require("registry.manage")
    f = ctx.db.get(ArchiveFolder, fid)
    if not f:
        raise NotFound()
    # no cycles
    p = body.parent_id
    while p:
        if p == f.id:
            raise Validation("لا يمكن نقل المجلد داخل نفسه")
        parent = ctx.db.get(ArchiveFolder, p)
        p = parent.parent_id if parent else None
    old = row(f)
    for k, v in body.model_dump().items():
        setattr(f, k, v)
    ctx.audit("registry.folder.update", "archive_folder", f.id, old=old, new=body.model_dump())
    ctx.commit()
    return row(f)


@router.delete("/folders/{fid}")
def delete_folder(fid: str, ctx: Ctx = Depends(get_ctx)):
    ctx.require("registry.manage")
    f = ctx.db.get(ArchiveFolder, fid)
    if not f:
        raise NotFound()
    if ctx.db.execute(select(ArchiveFolder.id).where(ArchiveFolder.parent_id == f.id)).first() or \
            ctx.db.execute(select(Document.id).where(Document.folder_id == f.id)).first():
        raise Conflict("المجلد غير فارغ")
    ctx.audit("registry.folder.delete", "archive_folder", f.id, old=row(f))
    ctx.db.delete(f)
    ctx.commit()
    return {"ok": True}


# ------------------------------------------------------------------ code preview
@router.get("/preview-code")
def preview_code(correspondent_id: str, entity_id: str, on: date | None = None, ctx: Ctx = Depends(get_ctx)):
    _can_read(ctx)
    c, e = ctx.db.get(Correspondent, correspondent_id), ctx.db.get(AddressedEntity, entity_id)
    if not c or not e:
        raise NotFound()
    code = oc.preview(ctx.db, c, e, on)
    return {"code": code, "latin": oc.latin(code)}


# ------------------------------------------------------------------ import from the previous system
class ImportIn(BaseModel):
    correspondents: list[dict] = []
    entities: list[dict] = []
    folders: list[dict] = []      # [{key, name, description, parent_key, sort_order}]
    categories: list[dict] = []   # [{name, description}]


@router.post("/import")
def import_registry(body: ImportIn, ctx: Ctx = Depends(get_ctx)):
    """Upsert by code (issuers/entities) or by name+parent (folders). Used once to copy the previous system's lists."""
    ctx.require("registry.manage")
    db, stats = ctx.db, {"correspondents": 0, "entities": 0, "folders": 0, "categories": 0}
    for r in body.correspondents:
        code = str(r.get("code") or "").strip()
        if not code or not r.get("name"):
            continue
        c = db.execute(select(Correspondent).where(Correspondent.code == code)).scalar_one_or_none() or Correspondent(code=code)
        c.name, c.title = str(r["name"]).strip(), (r.get("title") or None)
        c.sort_order, c.is_active = int(r.get("order") or r.get("sort_order") or 0), bool(r.get("is_active", True))
        db.add(c)
        db.flush()
        if r.get("next_seq"):
            oc.set_next_seq(db, c, int(r["next_seq"]))
        stats["correspondents"] += 1
    for r in body.entities:
        code = str(r.get("code") or "").strip()
        if not code or not r.get("name"):
            continue
        e = db.execute(select(AddressedEntity).where(AddressedEntity.code == code)).scalar_one_or_none() or AddressedEntity(code=code)
        e.name = str(r["name"]).strip()
        e.category = r.get("category") if r.get("category") in ENTITY_CATEGORIES else "member"
        for k in ("delegate_name", "delegate_title", "senior_name", "senior_title", "notes"):
            setattr(e, k, (r.get(k) or None))
        e.sort_order, e.is_active = int(r.get("order") or r.get("sort_order") or 0), bool(r.get("is_active", True))
        db.add(e)
        stats["entities"] += 1
    keymap: dict[str, str] = {}
    pending = list(body.folders)
    for _ in range(20):  # parents first
        rest = []
        for r in pending:
            pk_ = r.get("parent_key")
            if pk_ and str(pk_) not in keymap:
                rest.append(r)
                continue
            parent_id = keymap.get(str(pk_)) if pk_ else None
            f = db.execute(select(ArchiveFolder).where(ArchiveFolder.name == r["name"], ArchiveFolder.parent_id.is_(parent_id) if parent_id is None
                                                       else ArchiveFolder.parent_id == parent_id)).scalar_one_or_none()
            if f is None:
                f = ArchiveFolder(name=str(r["name"]).strip(), parent_id=parent_id)
                db.add(f)
            f.description, f.sort_order = r.get("description") or None, int(r.get("sort_order") or 0)
            db.flush()
            keymap[str(r.get("key"))] = f.id
            stats["folders"] += 1
        if not rest:
            break
        pending = rest
    existing_cats = {c.name_ar: c for c in db.execute(select(DocumentCategory)).scalars()}
    for i, r in enumerate(body.categories):
        name = str(r.get("name") or "").strip()
        if not name or name in existing_cats:
            continue
        n = db.execute(select(func.count()).select_from(DocumentCategory)).scalar() or 0
        db.add(DocumentCategory(code=f"cat{n + 1:03d}", name_ar=name))
        db.flush()
        stats["categories"] += 1
    ctx.audit("registry.import", "registry", None, new=stats)
    ctx.commit()
    return stats


@router.get("/categories")
def list_categories(ctx: Ctx = Depends(get_ctx)):
    _can_read(ctx)
    return [{"id": c.id, "name": c.name_ar, "code": c.code, "parent_id": c.parent_id}
            for c in ctx.db.execute(select(DocumentCategory).order_by(DocumentCategory.name_ar)).scalars()]
