"""全量重建：kb.db / vectors 是可重建缓存，从 raw + notes 文件重建。双机同步后调用。"""

from __future__ import annotations

import json
import logging

from app.core import db, tasks, util
from app.core import store as file_store
from app.core.vectors import get_vector_store
from app.ingest import pipeline
from app.notes import service
from app.sync import sidecar

log = logging.getLogger("kb.sync.rebuild")


def apply_source_deletions() -> int:
    """应用同步来的来源删除 tombstone，清理本机可重建缓存。"""
    removed = 0
    vs = get_vector_store()
    from app.notes import attachments

    for sid in sidecar.deleted_ids():
        if not db.one("SELECT id FROM sources WHERE id=?", (sid,)):
            continue
        # 原件信息在删库前取好（source_files 行随 sources 级联删除）
        file_rows = db.q("SELECT * FROM source_files WHERE source_id=?", (sid,))
        chash = (db.one("SELECT dedup_key FROM sources WHERE id=?", (sid,)) or {}).get("dedup_key") or ""
        ref_notes = [
            r["id"]
            for r in db.q(
                "SELECT n.id FROM notes n, json_each(COALESCE(NULLIF(n.source_ids, ''), '[]')) je WHERE je.value = ?",
                (sid,),
            )
        ]
        service.rewrite_source_refs(sid)
        seg_ids = [r["id"] for r in db.q("SELECT id FROM segments WHERE source_id=?", (sid,))]
        vs.delete_segments(seg_ids)
        vs.delete_titles([sid])
        db.x("DELETE FROM category_items WHERE item_kind='source' AND item_id=?", (sid,))
        db.x("DELETE FROM pdf_highlights WHERE source_id=?", (sid,))
        db.x("DELETE FROM sources WHERE id=?", (sid,))
        try:
            attachments.cleanup_source_files(sid, ref_notes, file_rows, chash)
        except Exception as e:
            log.debug("attachment cleanup after tombstone failed %s: %s", sid, e)
        removed += 1
    return removed


def rebuild_all(job_id: str = "") -> dict:
    def prog(p: float, msg: str = "") -> None:
        if job_id:
            tasks.set_progress(job_id, p, msg)

    vs = get_vector_store()
    apply_source_deletions()
    # 1) 清空派生数据
    db.x("DELETE FROM segments")
    # 直接删除向量表以彻底重建
    for name in ("segments", "notes", "titles", "note_sections"):
        try:
            if name in vs._tables():
                vs.db.drop_table(name)
        except Exception as e:
            log.debug("drop vector table %s skipped: %s", name, e)
    db.x("DELETE FROM note_sections")
    db.x("DELETE FROM anchors")
    prog(0.2, "重建 segments + 向量")

    # 0) 从 sidecar 重建 sources/source_files（从机空库的关键场景）
    existing = {r["id"] for r in db.q("SELECT id FROM sources")}
    restored = 0
    for s in sidecar.load_all():
        if s.get("id") in existing:
            continue
        try:
            raw = file_store.resolve(s.get("raw_path") or "")
        except Exception as e:
            log.debug("sidecar raw path skipped for %s: %s", s.get("id"), e)
            continue
        if not raw.exists():
            continue
        db.x(
            "INSERT OR IGNORE INTO sources(id,type,title,authors,external_id,dedup_key,url,status,meta,created_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (s["id"], s.get("type", ""), s.get("title", ""), s.get("authors", ""), s.get("external_id", ""),
             s.get("dedup_key", ""), s.get("url", ""), "ready",
             json.dumps(s.get("meta") or {}, ensure_ascii=False), s.get("created_at") or db.utcnow()),
        )
        db.x(
            "INSERT OR IGNORE INTO source_files(id,source_id,raw_path,filename,version,sha256,ts) VALUES (?,?,?,?,1,?,?)",
            (util.new_id("f_"), s["id"], s.get("raw_path", ""), s.get("filename", ""),
             s.get("sha256", ""), db.utcnow()),
        )
        restored += 1
        existing.add(s["id"])

    # 2) 重新解析所有来源
    sources = db.q("SELECT id, title, authors, status FROM sources")
    for i, s in enumerate(sources):
        try:
            pipeline.reindex_source(s["id"])
            pipeline._store_title(s["id"], s["title"], s["authors"])
        except Exception as e:
            log.warning("reindex failed for %s: %s", s["id"], e)
        if job_id and (i % 5 == 0):
            prog(0.2 + 0.5 * (i + 1) / max(1, len(sources)), f"source {i + 1}/{len(sources)}")

    # 3) 重新嵌入笔记 + 段落
    prog(0.75, "重建笔记索引")
    imported_notes = service.import_note_files()  # 同步带来的对端笔记文件先注册进 notes 表
    notes = db.q("SELECT id FROM notes")
    for n in notes:
        doc = service.get_doc(n["id"])
        if doc:
            service.persist_sections(n["id"], doc)
            service.persist_vector(n["id"], doc)
    prog(1.0, "完成")
    return {"sources": len(sources), "notes": len(notes), "sources_restored": restored,
            "notes_imported": imported_notes}


def note_file_sync_hook(note_id: str, message: str = "note: save") -> None:
    """笔记落盘后自动提交 notes/ git 仓库（审计 + 回滚基础）。"""
    try:
        from app.sync import gitnotes

        gitnotes.commit(message)
    except Exception as e:
        log.warning("note git commit failed (%s): %s", note_id, e)


def startup_sync() -> dict:
    """启动时：初始化仓库 → 吸收对端变更 → 注册对端笔记文件 → 解析冲突。"""
    from app.agents import sync_resolver
    from app.notes import service
    from app.sync import gitnotes

    out = {"init": False, "absorbed": False, "notes_imported": 0, "conflicts": []}
    try:
        gitnotes.init()
        out["init"] = True
        # 先消解 Syncthing 冲突，再吸收普通工作区变更；否则先 commit ours 会把
        # HEAD 当成三方合并 base，导致远端版本覆盖本地未提交的 auto 编辑。
        out["conflicts"] = sync_resolver.resolve_all()
        out["absorbed"] = gitnotes.absorb_peer_changes()
        apply_source_deletions()
        # 在所有文件变更（包括冲突合并）完成后刷新一次缓存。
        out["notes_imported"] = service.import_note_files()
    except Exception as e:
        out["error"] = str(e)
    return out


def poll_conflicts() -> list[dict]:
    """定时轮询：检测并消解 Syncthing 生成的冲突文件。"""
    from app.agents import sync_resolver
    from app.sync import gitnotes

    gitnotes.init()
    resolved = sync_resolver.resolve_all()
    if resolved:
        # 手动/定时消解后同样要刷新缓存，否则 QA 仍会看到冲突前的内容。
        service.import_note_files()
    return resolved
