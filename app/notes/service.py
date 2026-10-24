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
    return f"notes/{note_id}/note.md"


def note_path(note_id: str):
    return paths.notes_dir() / note_id / "note.md"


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
    old_ids = [r["id"] for r in db.q("SELECT id FROM note_sections WHERE note_id=?", (note_id,))]
    try:
        get_vector_store().delete_note_sections(old_ids)
    except Exception as e:
        log.warning("old note section vector cleanup failed %s: %s", note_id, e)
    db.x("DELETE FROM anchors WHERE note_id=?", (note_id,))
    old_rows = db.q("SELECT id, kind, heading, body_md FROM note_sections WHERE note_id=?", (note_id,))
    old_auto: dict[tuple[str, str], list[str]] = {}
    for row in old_rows:
        if row["kind"] == "auto":
            old_auto.setdefault((row["kind"], row["heading"]), []).append(row["id"])
    old_user = [r for r in old_rows if r["kind"] == "user"]
    used_ids = []
    for i, b in enumerate(doc.blocks):
        if b.kind == "auto":
            candidates = old_auto.get((b.kind, b.key), [])
            sid = candidates.pop(0) if candidates else None
        else:
            sid = next((r["id"] for r in old_user if r["body_md"] == b.body and r["id"] not in used_ids), None)
        sid = sid or util.new_id("ns_")
        used_ids.append(sid)
        db.x(
            "INSERT OR REPLACE INTO note_sections(id, note_id, seq, kind, heading, body_md, status) VALUES (?,?,?,?,?,?,?)",
            (sid, note_id, i, b.kind, b.key, b.body, "ok"),
        )
        if b.kind == "auto":
            anchors.sync_anchors(note_id, sid, b.body)
    if used_ids:
        marks = ",".join("?" * len(used_ids))
        db.x(f"DELETE FROM note_sections WHERE note_id=? AND id NOT IN ({marks})", (note_id, *used_ids))
    else:
        db.x("DELETE FROM note_sections WHERE note_id=?", (note_id,))


def persist_vector(note_id: str, doc: sections.NoteDoc) -> None:
    try:
        ov = doc.auto("overview")
        text = f"{doc.frontmatter.get('title','')}\n{(ov.body if ov else '')}"
        vec = get_embedder().embed([text])[0]
        vs = get_vector_store()
        vs.delete_notes([note_id])
        vs.upsert_notes([{"id": note_id, "vector": [float(x) for x in vec], "title": doc.frontmatter.get("title", "")}])
        rows = db.q("SELECT id, seq, body_md FROM note_sections WHERE note_id=? AND trim(body_md) != ''", (note_id,))
        if rows:
            vecs = get_embedder().embed([f"{doc.frontmatter.get('title', '')}\n{r['body_md']}" for r in rows])
            vs.upsert_note_sections([
                {"id": r["id"], "source_id": note_id, "seq": r["seq"], "vector": [float(x) for x in v]}
                for r, v in zip(rows, vecs, strict=True)
            ])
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
    # git 化：保存自动 commit（M5：审计 + 回滚 + 冲突三方合并的 base）。
    # 创建/保存/再生成/加来源都走这里；失败不阻塞保存（降级为仅本地文件）
    try:
        from app.sync import rebuild as sync_rebuild

        sync_rebuild.note_file_sync_hook(note_id, f"note: {actor} save {note_id}")
    except Exception as e:
        log.warning("note git commit failed (%s): %s", note_id, e)
    return md


def create_note(title: str, source_ids: list[str], note_type: str = "note") -> str:
    note_id = util.new_id("n_")
    db.x(
        "INSERT INTO notes(id, title, md_path, type, category_id, source_ids, status, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
        (note_id, title, note_rel(note_id), note_type, "", json.dumps(source_ids or [], ensure_ascii=False), "draft", db.utcnow(), db.utcnow()),
    )
    # 建笔记即补齐附件（home 来源从暂存落位、其他来源放副本）；失败不阻塞建笔记
    try:
        from app.notes import attachments

        attachments.ensure_note_attachments(note_id)
    except Exception as e:
        log.warning("ensure_note_attachments failed %s: %s", note_id, e)
    return note_id


def import_note_files() -> int:
    """扫描 notes/ 目录，把同步带来的对端笔记文件注册进 notes 表。

    布局：每笔记一个目录（<id>/note.md）；兼容旧平铺 <id>.md（对端仍是旧版时）。
    文件是唯一事实来源，DB 是可重建缓存：第二机首启 / DB 重建 / rebuild 后，
    对端笔记必须能从文件变可见（A3 演练发现此前缺失此路径）。
    已存在的行也刷新 metadata、sections 和向量；返回新注册条数。
    """
    d = paths.notes_dir()
    files: list[tuple[str, Path]] = []
    if d.exists():
        for p in sorted(d.glob("*/note.md")):
            files.append((p.parent.name, p))
        for p in sorted(d.glob("*.md")):  # 旧版对端同步来的平铺文件
            if p.parent == d:
                files.append((p.stem, p))
    file_ids = {nid for nid, _ in files}
    # 文件是事实来源：对端删除同步到本机后，清理 DB、sections 和向量缓存。
    # startup_sync 会先消解 *.conflict-*，因此这里不会误删尚未合并的冲突主文件。
    for row in db.q("SELECT id, status FROM notes"):
        if row["status"] == "draft":
            continue
        if row["id"] in file_ids:
            continue
        old_ids = [r["id"] for r in db.q("SELECT id FROM note_sections WHERE note_id=?", (row["id"],))]
        try:
            get_vector_store().delete_note_sections(old_ids)
            get_vector_store().delete_notes([row["id"]])
        except Exception as e:
            log.warning("deleted note vector cleanup failed %s: %s", row["id"], e)
        db.x("DELETE FROM category_items WHERE item_kind='note' AND item_id=?", (row["id"],))
        db.x("DELETE FROM notes WHERE id=?", (row["id"],))
    n = 0
    for nid, p in files:
        try:
            md = p.read_text(encoding="utf-8")
            meta, _ = sections.parse_frontmatter(md)
        except Exception as e:
            log.warning("note file import skipped %s: %s", p, e)
            continue
        existing = db.one("SELECT id, category_id FROM notes WHERE id=?", (nid,))
        if existing:
            category_id = meta.get("category") or existing["category_id"] or ""
            db.x(
                "UPDATE notes SET title=?, type=?, category_id=?, source_ids=?, status='ready', updated_at=? WHERE id=?",
                (meta.get("title", ""), meta.get("type", "note") or "note", category_id,
                 json.dumps(meta.get("source_ids", []) or [], ensure_ascii=False),
                 meta.get("updated") or db.utcnow(), nid),
            )
        else:
            db.x(
                "INSERT INTO notes(id, title, md_path, type, category_id, source_ids, status, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
                (nid, meta.get("title", ""), note_rel(nid), meta.get("type", "note") or "note",
                 meta.get("category", "") or "",
                 json.dumps(meta.get("source_ids", []) or [], ensure_ascii=False),
                 "ready", meta.get("created") or db.utcnow(), meta.get("updated") or db.utcnow()),
            )
            n += 1
        # 同步文件是事实来源：已有笔记也必须重建小节和向量缓存。
        doc = sections.parse_note(md)
        persist_sections(nid, doc)
        persist_vector(nid, doc)
        # 附件补齐：对端笔记引用本机来源（或反向）时，确保该笔记目录有附件副本
        try:
            from app.notes import attachments

            attachments.ensure_note_attachments(nid)
        except Exception as e:
            log.warning("ensure_note_attachments failed %s: %s", nid, e)
    return n


def delete_note(note_id: str, actor: str = "user") -> None:
    """删除笔记：目录（note.md + 附件副本）+ DB + 向量 + 分类 + git（Web 与 MCP 共用）。

    canonical 原件不随目录丢：本笔记是某来源的 home 时，原件先挪到仍引用
    该来源的其他笔记，或 _unfiled/<source_id>/。
    """
    if not db.one("SELECT id FROM notes WHERE id=?", (note_id,)):
        raise ValueError("note not found")
    try:
        get_vector_store().delete_note_sections(
            [r["id"] for r in db.q("SELECT id FROM note_sections WHERE note_id=?", (note_id,))]
        )
        get_vector_store().delete_notes([note_id])
    except Exception as e:
        log.warning("note vector cleanup failed %s: %s", note_id, e)
    from app.notes import attachments

    row = db.one("SELECT source_ids FROM notes WHERE id=?", (note_id,))
    for sid in json.loads((row or {}).get("source_ids") or "[]"):
        attachments.relocate_canonical(note_id, sid)
    d = paths.notes_dir() / note_id
    if d.is_dir():
        import shutil

        shutil.rmtree(d, ignore_errors=True)
    db.x("DELETE FROM note_sections WHERE note_id=?", (note_id,))
    db.x("DELETE FROM anchors WHERE note_id=?", (note_id,))
    db.x("DELETE FROM category_items WHERE item_kind='note' AND item_id=?", (note_id,))
    db.x("DELETE FROM notes WHERE id=?", (note_id,))
    db.record_event(actor, "note-deleted", note_id)
    try:
        from app.sync import rebuild as sync_rebuild

        sync_rebuild.note_file_sync_hook(note_id, f"note: delete {note_id}")
    except Exception as e:
        log.warning("note git commit failed (%s): %s", note_id, e)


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


def rewrite_source_refs(source_id: str, replacement: str | None = None) -> int:
    """删除或合并来源时同步更新笔记 frontmatter，避免 source_ids 残留。"""
    changed = 0
    for row in db.q("SELECT id FROM notes"):
        doc = get_doc(row["id"])
        if not doc:
            continue
        ids = list(doc.frontmatter.get("source_ids", []) or [])
        if source_id not in ids:
            continue
        new_ids: list[str] = []
        for sid in ids:
            value = replacement if sid == source_id else sid
            if value and value not in new_ids:
                new_ids.append(value)
        md = sections.set_frontmatter(read_note(row["id"]), source_ids=new_ids, updated=db.utcnow())
        persist_note(row["id"], md, "user")
        changed += 1
    return changed
