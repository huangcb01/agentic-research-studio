"""笔记 API：CRUD、编辑器、分段再生成（diff 审批）、锚点、版本。"""

from __future__ import annotations

import logging

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse

from app.core import db, util
from app.notes import anchors, generator, sections, service, versions

log = logging.getLogger("kb.api.notes")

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
    rows = db.q(
        f"SELECT id, title, status, created_at, updated_at, source_ids, category_id, md_path FROM notes{where} ORDER BY updated_at DESC LIMIT ?",
        (*args, limit),
    )
    for r in rows:
        r["source_ids"] = util.jloads(r["source_ids"], [])
        r["files"] = service.note_files(r["id"])
    return {"notes": rows}


@router.get("/file")
def note_file(path: str = ""):
    """按 notes/ 下相对路径取笔记目录里的文件（层级展示 / 附件打开）。

    防穿越：resolve 后必须落在 notes 目录内；.git 内容不对外。
    """
    from app.core import paths

    rel = (path or "").lstrip("/")
    if not rel or ".." in rel.split("/") or rel.startswith(".git"):
        raise HTTPException(400, "invalid path")
    nd = paths.notes_dir().resolve()
    p = (nd / rel).resolve()
    if p == nd or nd not in p.parents or not p.is_file() or ".git" in p.parts:
        raise HTTPException(404, "not found")
    if p.suffix.lower() == ".pdf":
        return FileResponse(p, media_type="application/pdf")
    if p.suffix.lower() in (".md", ".markdown", ".txt"):
        return FileResponse(p, media_type="text/plain; charset=utf-8")
    return FileResponse(p, filename=p.name)


@router.post("")
def create_note(body: dict):
    title = (body.get("title") or "未命名笔记").strip() or "未命名笔记"
    sids = body.get("source_ids", []) or []
    note_id = service.create_note(title, sids)

    # 空白笔记立即可编辑；带来源的 AI 生成放入后台，避免创建动作阻塞数分钟。
    skeleton = sections.build_note_md(title, sids, db.utcnow(), {})
    service.persist_note(note_id, skeleton, "user")
    if not sids:
        return {"note_id": note_id, "status": "ready"}

    from app.workers import base

    job_id = base.launch("note", "--note-id", note_id, agent="note-writer")
    return {"note_id": note_id, "job_id": job_id, "status": "processing"}


@router.get("/{note_id}")
def get_note(note_id: str):
    md = _md_or_404(note_id)
    doc = sections.parse_note(md)
    return {
        "note_id": note_id,
        "md": md,
        "md_path": service.note_rel(note_id),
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
    # 新来源的附件副本补进笔记目录（失败不阻塞）
    try:
        from app.notes import attachments

        attachments.ensure_note_attachments(note_id)
    except Exception as e:
        log.warning("ensure_note_attachments failed %s: %s", note_id, e)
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
    if not db.one("SELECT id FROM notes WHERE id=?", (note_id,)):
        raise HTTPException(404, "note not found")
    try:
        service.delete_note(note_id)
    except ValueError as e:
        raise HTTPException(404, str(e)) from e
    return {"deleted": note_id}
