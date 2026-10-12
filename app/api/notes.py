"""笔记 API：CRUD、编辑器、分段再生成（diff 审批）、锚点、版本。"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException

from app.core import db, util
from app.notes import anchors, generator, sections, service, versions

router = APIRouter()


def _md_or_404(note_id: str) -> str:
    if not db.one("SELECT id FROM notes WHERE id=?", (note_id,)):
        raise HTTPException(404, "note not found")
    return service.read_note(note_id)


@router.get("")
def list_notes(q: str = "", limit: int = 200):
    conds, args = [], []
    if q:
        conds.append("title LIKE ?")
        args.append(f"%{q}%")
    where = (" WHERE " + " AND ".join(conds)) if conds else ""
    rows = db.q(f"SELECT id, title, status, created_at, updated_at, source_ids FROM notes{where} ORDER BY updated_at DESC LIMIT ?", (*args, limit))
    for r in rows:
        r["source_ids"] = util.jloads(r["source_ids"], [])
    return {"notes": rows}


@router.post("")
def create_note(body: dict):
    title = (body.get("title") or "未命名笔记").strip() or "未命名笔记"
    sids = body.get("source_ids", []) or []
    note_id = service.create_note(title, sids)
    md = generator.generate_note_md(title, sids)
    service.persist_note(note_id, md, "ai")
    return {"note_id": note_id}


@router.get("/{note_id}")
def get_note(note_id: str):
    md = _md_or_404(note_id)
    doc = sections.parse_note(md)
    return {
        "note_id": note_id,
        "md": md,
        "frontmatter": doc.frontmatter,
        "blocks": [{"kind": b.kind, "key": b.key, "body": b.body} for b in doc.blocks],
        "sections": db.q("SELECT id, seq, kind, heading FROM note_sections WHERE note_id=? ORDER BY seq", (note_id,)),
        "anchors": anchors.resolve(md),
        "versions": versions.list_versions(note_id),
    }


@router.put("/{note_id}")
def save_note(note_id: str, body: dict):
    _md_or_404(note_id)
    md = body.get("md") or ""
    service.persist_note(note_id, md, "user")
    db.record_event("user", "note-saved", note_id)
    return get_note(note_id)


@router.post("/{note_id}/regenerate")
def regenerate(note_id: str, body: dict):
    """生成候选（不写入）。返回 new_md + diff + user_preserved，供前端审批。"""
    old_md = _md_or_404(note_id)
    doc = sections.parse_note(old_md)
    sids = doc.frontmatter.get("source_ids", []) or []
    key = (body.get("key") or "").strip()
    if key:
        if key not in [k for k, _ in sections.CANONICAL_AUTO]:
            raise HTTPException(400, "unknown auto section key")
        new_md = generator.regenerate_section_md(old_md, key, sids)
        changed = [key]
    else:
        new_md = generator.generate_note_md(doc.frontmatter.get("title", ""), sids, existing_md=old_md)
        changed = [k for k, _ in sections.CANONICAL_AUTO]
    return {
        "new_md": new_md,
        "diff": versions.diff(old_md, new_md),
        "changed": changed,
        "user_preserved": sections.parse_note(new_md).user_text() == doc.user_text(),
    }


@router.post("/{note_id}/regenerate/apply")
def apply_regenerate(note_id: str, body: dict):
    _md_or_404(note_id)
    md = body.get("md") or ""
    service.persist_note(note_id, md, "ai")
    db.record_event("agent:note-writer", "note-regenerated", note_id)
    return get_note(note_id)


@router.post("/{note_id}/add-source")
def add_source(note_id: str, body: dict):
    old_md = _md_or_404(note_id)
    doc = sections.parse_note(old_md)
    sids = list(doc.frontmatter.get("source_ids", []) or [])
    sid = (body.get("source_id") or "").strip()
    if not sid:
        raise HTTPException(400, "source_id required")
    if sid not in sids:
        sids.append(sid)
    new_md = generator.generate_note_md(doc.frontmatter.get("title", ""), sids, existing_md=old_md)
    service.persist_note(note_id, new_md, "ai")
    return get_note(note_id)


@router.get("/{note_id}/versions")
def list_versions(note_id: str):
    _md_or_404(note_id)
    return {"versions": versions.list_versions(note_id)}


@router.get("/{note_id}/versions/{rev}")
def get_version(note_id: str, rev: int):
    v = versions.get_version(note_id, rev)
    if not v:
        raise HTTPException(404, "version not found")
    return v


@router.delete("/{note_id}")
def delete_note(note_id: str):
    from app.core.vectors import get_vector_store

    if not db.one("SELECT id FROM notes WHERE id=?", (note_id,)):
        raise HTTPException(404, "note not found")
    get_vector_store().delete_note_sections([r["id"] for r in db.q("SELECT id FROM note_sections WHERE note_id=?", (note_id,))])
    get_vector_store().delete_notes([note_id])
    p = service.note_path(note_id)
    if p.exists():
        p.unlink()
    db.x("DELETE FROM category_items WHERE item_kind='note' AND item_id=?", (note_id,))
    db.x("DELETE FROM notes WHERE id=?", (note_id,))
    db.record_event("user", "note-deleted", note_id)
    from app.sync import rebuild as sync_rebuild

    sync_rebuild.note_file_sync_hook(note_id, f"note: delete {note_id}")
    return {"deleted": note_id}
