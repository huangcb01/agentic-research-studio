"""笔记落盘 + 持久化：文件是唯一事实来源，DB 段落/锚点/向量是可重建缓存。"""

from __future__ import annotations

import json
import logging

from app.core import db, paths, util
from app.core.vectors import get_embedder, get_vector_store
from app.notes import anchors, sections, versions

log = logging.getLogger("kb.notes")

# ---------------- 文件 IO ----------------

def note_rel(note_id: str) -> str:
    return f"notes/{note_id}.md"


def note_path(note_id: str):
    return paths.notes_dir() / f"{note_id}.md"


def read_note(note_id: str) -> str:
    p = note_path(note_id)
    return p.read_text(encoding="utf-8") if p.exists() else ""


def write_note(note_id: str, md: str) -> None:
    p = note_path(note_id)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".md.tmp")
    tmp.write_text(md, encoding="utf-8")
    tmp.replace(p)


# ---------------- 持久化 ----------------

def persist_sections(note_id: str, doc: sections.NoteDoc) -> None:
    db.x("DELETE FROM note_sections WHERE note_id=?", (note_id,))
    db.x("DELETE FROM anchors WHERE note_id=?", (note_id,))
    for i, b in enumerate(doc.blocks):
        sid = util.new_id("ns_")
        db.x(
            "INSERT INTO note_sections(id, note_id, seq, kind, heading, body_md, status) VALUES (?,?,?,?,?,?,?)",
            (sid, note_id, i, b.kind, b.key, b.body, "ok"),
        )
        if b.kind == "auto":
            anchors.sync_anchors(note_id, sid, b.body)


def persist_vector(note_id: str, doc: sections.NoteDoc) -> None:
    try:
        ov = doc.auto("overview")
        text = f"{doc.frontmatter.get('title','')}\n{(ov.body if ov else '')}"
        vec = get_embedder().embed([text])[0]
        vs = get_vector_store()
        vs.delete_notes([note_id])
        vs.upsert_notes([{"id": note_id, "vector": [float(x) for x in vec], "title": doc.frontmatter.get("title", "")}])
    except Exception as e:
        log.warning("note vector persist failed %s: %s", note_id, e)


def persist_note(note_id: str, md: str, actor: str) -> str:
    """把 md 全文落盘 + 写 DB（段落/锚点/向量/版本）。假定 notes 行已存在。"""
    write_note(note_id, md)
    meta, _ = sections.parse_frontmatter(md)
    db.x(
        "UPDATE notes SET title=?, source_ids=?, status='ready', updated_at=? WHERE id=?",
        (meta.get("title", ""), json.dumps(meta.get("source_ids", []) or [], ensure_ascii=False), db.utcnow(), note_id),
    )
    doc = sections.parse_note(md)
    persist_sections(note_id, doc)
    persist_vector(note_id, doc)
    versions.save_version(note_id, md, actor)
    return md


def create_note(title: str, source_ids: list[str], note_type: str = "note") -> str:
    note_id = util.new_id("n_")
    db.x(
        "INSERT INTO notes(id, title, md_path, type, category_id, source_ids, status, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
        (note_id, title, note_rel(note_id), note_type, "", json.dumps(source_ids or [], ensure_ascii=False), "draft", db.utcnow(), db.utcnow()),
    )
    return note_id


def get_doc(note_id: str) -> sections.NoteDoc | None:
    row = db.one("SELECT * FROM notes WHERE id=?", (note_id,))
    if not row:
        return None
    md = read_note(note_id)
    doc = sections.parse_note(md) if md else sections.NoteDoc()
    return doc


def source_ids_of(note_id: str) -> list[str]:
    doc = get_doc(note_id)
    if not doc:
        return []
    return doc.frontmatter.get("source_ids", []) or []


def backfill_source_ids() -> int:
    """从 frontmatter 文件回填 notes.source_ids 列（migration v6 后的一次性维护）。"""
    n = 0
    for row in db.q("SELECT id FROM notes WHERE COALESCE(source_ids, '[]') IN ('', '[]')"):
        ids = source_ids_of(row["id"])
        if ids:
            db.x("UPDATE notes SET source_ids=? WHERE id=?", (json.dumps(ids, ensure_ascii=False), row["id"]))
            n += 1
    return n
