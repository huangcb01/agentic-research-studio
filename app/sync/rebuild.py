"""全量重建：kb.db / vectors 是可重建缓存，从 raw + notes 文件重建。双机同步后调用。"""

from __future__ import annotations

from app.core import db, tasks
from app.core.vectors import get_vector_store
from app.ingest import pipeline
from app.notes import service


def rebuild_all(job_id: str = "") -> dict:
    def prog(p: float, msg: str = "") -> None:
        if job_id:
            tasks.set_progress(job_id, p, msg)

    vs = get_vector_store()
    # 1) 清空派生数据
    db.x("DELETE FROM segments")
    # 直接删除向量表以彻底重建
    for name in ("segments", "notes", "titles"):
        try:
            if name in vs._tables():
                vs.db.drop_table(name)
        except Exception:
            pass
    db.x("DELETE FROM note_sections")
    db.x("DELETE FROM anchors")
    prog(0.2, "重建 segments + 向量")

    # 2) 重新解析所有来源
    sources = db.q("SELECT id, title, authors, status FROM sources")
    for i, s in enumerate(sources):
        try:
            pipeline.reindex_source(s["id"])
            pipeline._store_title(s["id"], s["title"], s["authors"])
        except Exception:
            pass
        if job_id and (i % 5 == 0):
            prog(0.2 + 0.5 * (i + 1) / max(1, len(sources)), f"source {i + 1}/{len(sources)}")

    # 3) 重新嵌入笔记 + 段落
    prog(0.75, "重建笔记索引")
    notes = db.q("SELECT id FROM notes")
    for n in notes:
        doc = service.get_doc(n["id"])
        if doc:
            service.persist_sections(n["id"], doc)
            service.persist_vector(n["id"], doc)
    prog(1.0, "完成")
    return {"sources": len(sources), "notes": len(notes)}


def note_file_sync_hook(note_id: str, message: str = "note: save") -> None:
    """笔记落盘后自动提交 notes/ git 仓库（审计 + 回滚基础）。"""
    try:
        from app.sync import gitnotes

        gitnotes.commit(message)
    except Exception:
        pass


def startup_sync() -> dict:
    """启动时：初始化仓库 → 吸收对端变更 → 解析冲突。"""
    from app.agents import sync_resolver
    from app.sync import gitnotes

    out = {"init": False, "absorbed": False, "conflicts": []}
    try:
        gitnotes.init()
        out["init"] = True
        out["absorbed"] = gitnotes.absorb_peer_changes()
        out["conflicts"] = sync_resolver.resolve_all()
    except Exception as e:
        out["error"] = str(e)
    return out


def poll_conflicts() -> list[dict]:
    """定时轮询：检测并消解 Syncthing 生成的冲突文件。"""
    from app.agents import sync_resolver
    from app.sync import gitnotes

    gitnotes.init()
    return sync_resolver.resolve_all()
