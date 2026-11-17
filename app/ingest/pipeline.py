"""入库编排：prepare(快,同步) + run_ingest(慢,后台 job)。

prepare: 存 raw → 解析 → 去重 → 建 source 行(parsing)。
run_ingest: 分段+嵌入 → 生成笔记 → 分类 → 置 ready。
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
from pathlib import Path

from app.core import db, store, tasks, util
from app.core.vectors import get_embedder, get_vector_store
from app.ingest import dedup, parsers
from app.notes import generator, service
from app.sync import sidecar

log = logging.getLogger("kb.pipeline")


def _detect_stype(filename: str, source_type: str) -> str:
    if source_type:
        return source_type
    from app.ingest.parsers import audio as _audio

    if _audio.is_audio(filename):
        return "audio"
    f = filename.lower()
    if f.endswith(".pptx"):
        return "slides"
    if f.endswith(".pdf"):
        return "paper"
    return "text"  # 未知扩展名按 text 兜底（当 paper 会走 PDF 解析必失败）


def prepare(data: bytes, filename: str, source_type: str = "", external_id: str = "", url: str = "") -> dict:
    # 原件先落暂存区（笔记此时还不存在）；run_ingest 建好笔记后移入笔记目录
    raw_rel, is_new = store.save_incoming(data)
    chash = raw_rel.rsplit("/", 1)[-1]  # 暂存路径 basename 即 sha256，免重复计算
    try:
        parsed = parsers.parse(data, filename, source_type)
    except Exception:
        # 解析失败：删除本次新写的暂存件，不留无主文件（重复内容不动）；清理失败不掩盖原错误
        if is_new:
            with contextlib.suppress(Exception):
                store.resolve(raw_rel).unlink(missing_ok=True)
        raise
    title = parsed.title or filename

    hard, soft = dedup.check(external_id, chash, title, parsed.authors)
    if hard:
        existing, reason = hard
        db.record_event("system", "dedup-hit", existing["id"], {"reason": reason, "filename": filename})
        return {"duplicate_of": existing["id"], "source_id": existing["id"], "reason": reason, "title": existing["title"]}

    source_id = util.new_id("src_")
    ts = util.utcnow()
    db.x(
        "INSERT INTO sources(id,type,title,authors,external_id,dedup_key,url,status,meta,created_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
        (source_id, _detect_stype(filename, source_type), title, parsed.authors, external_id, chash, url,
         "parsing", json.dumps(parsed.meta, ensure_ascii=False), ts),
    )
    db.x(
        "INSERT INTO source_files(id,source_id,raw_path,filename,version,sha256,ts) VALUES (?,?,?,?,1,?,?)",
        (util.new_id("f_"), source_id, raw_rel, filename, chash, util.utcnow()),
    )
    # 来源元数据 sidecar：从机空库可经 rebuild-index 恢复 sources 表
    sidecar.write_source(
        {"id": source_id, "type": _detect_stype(filename, source_type), "title": title,
         "authors": parsed.authors, "external_id": external_id, "dedup_key": chash,
         "url": url, "created_at": ts, "meta": parsed.meta},
        filename, raw_rel, chash,
    )
    return {"source_id": source_id, "title": title, "parsed": parsed, "raw": raw_rel, "suggestions": soft}


def _store_segments(source_id: str, parsed) -> None:
    emb = get_embedder()
    vs = get_vector_store()
    seg_rows, vec_rows, texts = [], [], []
    for i, seg in enumerate(parsed.segments):
        sid = util.seg_id(source_id, i)
        h = hashlib.sha256(seg.text.encode()).hexdigest()[:16]
        seg_rows.append((sid, source_id, i, seg.kind, seg.heading_path,
                         json.dumps(seg.locator, ensure_ascii=False), seg.text, h))
        texts.append(seg.text)
    if texts:
        vecs = emb.embed(texts)
        vec_rows = [
            {"id": util.seg_id(source_id, i), "vector": [float(x) for x in v], "source_id": source_id, "seq": i}
            for i, v in enumerate(vecs)
        ]
    # OR REPLACE：seg id 是 (source_id, seq) 的确定性函数，失败重跑/重建时同 id 必须幂等覆盖
    # （FTS 由 AFTER DELETE/INSERT 触发器同步，向量侧 upsert_segments 本身幂等）
    db.exec_many(
        "INSERT OR REPLACE INTO segments(id, source_id, seq, kind, heading_path, locator, text, hash) VALUES (?,?,?,?,?,?,?,?)",
        seg_rows,
    )
    vs.upsert_segments(vec_rows)


def _store_title(source_id: str, title: str, authors: str) -> None:
    try:
        vec = get_embedder().embed([f"{title} {authors}"])[0]
        get_vector_store().upsert_titles([{"id": source_id, "vector": [float(x) for x in vec], "title": title}])
    except Exception as e:
        log.warning("title vector persist failed %s: %s", source_id, e)


def _classify(source_id: str, note_id: str) -> None:
    try:
        from app.classify import tree as classify

        classify.on_ingest(source_id, note_id)
    except Exception:
        db.record_event("agent:classifier", "classify-skip", source_id)


def run_ingest(source_id: str, parsed, job_id: str = "", note_id: str | None = None) -> dict:
    """note_id 传既有笔记则复用（失败重跑不重复建笔记），否则新建。"""
    def progress(p: float, msg: str = "") -> None:
        if job_id:
            tasks.set_progress(job_id, p, msg)

    try:
        progress(0.3, "分段 + 嵌入")
        _store_segments(source_id, parsed)
        meta = db.one("SELECT title, authors FROM sources WHERE id=?", (source_id,))
        if not meta:
            # 来源在 job 运行期间被删除 → 早退（不生成孤儿笔记）
            progress(1.0, "来源已被删除，跳过入库")
            return {"source_id": source_id, "note_id": "", "segments": 0, "skipped": "source_deleted"}
        _store_title(source_id, meta["title"], meta["authors"] or "")

        progress(0.6, "生成笔记")
        if not note_id:
            note_id = service.create_note(meta["title"], [source_id])
        md = generator.generate_note_md(meta["title"], [source_id])
        service.persist_note(note_id, md, "ai")
        # 原件落位：_incoming 暂存 → 笔记目录（<note_id>/<原始文件名>），幂等
        try:
            from app.notes import attachments

            attachments.place_to_note(source_id, note_id)
        except Exception as e:
            log.warning("attachment placement failed %s: %s", source_id, e)

        progress(0.85, "分类")
        _classify(source_id, note_id)

        db.x("UPDATE sources SET status='ready' WHERE id=?", (source_id,))
        db.record_event("agent:ingest", "source-ready", source_id, {"note_id": note_id, "segments": parsed.n_segments})
        progress(1.0, "完成")
        return {"source_id": source_id, "note_id": note_id, "segments": parsed.n_segments}
    except Exception as e:
        # 中途失败（如笔记生成 LLM 故障）不能把来源永久留在 parsing：标 failed + 记事件，用户可 /retry 一键重跑
        db.x("UPDATE sources SET status='failed' WHERE id=?", (source_id,))
        db.record_event("agent:ingest", "source-failed", source_id, {"error": str(e)[:200]})
        raise


def retry_ingest(source_id: str) -> str:
    """失败/parsing 来源一键重跑：重解析原件 → 重跑入库链路（复用既有笔记）。返回 job_id。"""
    if not db.one("SELECT id FROM sources WHERE id=?", (source_id,)):
        raise ValueError("unknown source")
    from app.notes import attachments

    if not db.one("SELECT id FROM source_files WHERE source_id=?", (source_id,)):
        raise ValueError("no raw file to reparse")
    resolved = attachments.resolve_file(source_id)  # 记录路径缺失时按 sha256 自愈（用户改名）
    if not resolved:
        raise ValueError("raw file missing (re-upload first)")
    f, raw = resolved
    parsed = parsers.parse(Path(raw).read_bytes(), f["filename"], "")
    note = db.one(
        "SELECT n.id FROM notes n, json_each(COALESCE(NULLIF(n.source_ids, ''), '[]')) je "
        "WHERE je.value = ? ORDER BY n.updated_at DESC LIMIT 1",
        (source_id,),
    )
    return tasks.submit("ingest", run_ingest, source_id, parsed, note_id=note["id"] if note else None, agent="ingest")


def reindex_source(source_id: str) -> int:
    from app.notes import attachments

    resolved = attachments.resolve_file(source_id)
    if not resolved:
        return 0
    f, raw = resolved
    parsed = parsers.parse(Path(raw).read_bytes(), f["filename"])
    seg_ids = [r["id"] for r in db.q("SELECT id FROM segments WHERE source_id=?", (source_id,))]
    db.x("DELETE FROM segments WHERE source_id=?", (source_id,))
    get_vector_store().delete_segments(seg_ids)  # 用查出的真实 id 删向量（不再硬编码 range）
    _store_segments(source_id, parsed)
    return parsed.n_segments


def edit_segment_text(source_id: str, seq: int, text: str, actor: str = "user") -> str:
    """逐段纠错：修改片段文本并重嵌入向量（Web 与 MCP 共用）。返回 segment_id。"""
    if not db.one("SELECT id FROM sources WHERE id=?", (source_id,)):
        raise ValueError("unknown source")
    seg = db.one("SELECT * FROM segments WHERE source_id=? AND seq=?", (source_id, seq))
    if not seg:
        raise ValueError("segment not found")
    text = (text or "").strip()
    if not text:
        raise ValueError("text required")
    db.x("UPDATE segments SET text=?, hash=? WHERE id=?", (text, hashlib.sha256(text.encode()).hexdigest()[:16], seg["id"]))
    try:
        # 函数内延迟导入：与调用方（API 测试等）对 app.core.vectors 的运行时 patch 保持兼容
        from app.core.vectors import get_embedder, get_vector_store

        vec = get_embedder().embed([text])[0]
        get_vector_store().upsert_segments(
            [{"id": seg["id"], "vector": [float(x) for x in vec], "source_id": source_id, "seq": seq}]
        )
    except Exception as e:
        # 文本已落库，重嵌入失败只影响向量召回（向量停留在旧值）——必须留痕，否则与"召回差"不可区分
        log.warning("segment re-embed failed %s#%s: %s", source_id, seq, e)
    db.record_event(actor, "segment-edited", source_id, {"seq": seq})
    return seg["id"]


def delete_source(source_id: str, actor: str = "user") -> None:
    """删除来源：笔记引用改写 + 向量/索引/分类/原件清理（Web 与 MCP 共用）。"""
    from app.notes import attachments
    from app.notes import service as note_service

    if not db.one("SELECT id FROM sources WHERE id=?", (source_id,)):
        raise ValueError("unknown source")
    from app.core.vectors import get_vector_store

    # 原件信息在删库前取好（source_files 行随 sources 级联删除）
    file_rows = db.q("SELECT * FROM source_files WHERE source_id=?", (source_id,))
    chash = (db.one("SELECT dedup_key FROM sources WHERE id=?", (source_id,)) or {}).get("dedup_key") or ""
    ref_notes = [
        r["id"]
        for r in db.q(
            "SELECT n.id FROM notes n, json_each(COALESCE(NULLIF(n.source_ids, ''), '[]')) je WHERE je.value = ?",
            (source_id,),
        )
    ]
    note_service.rewrite_source_refs(source_id)
    vs = get_vector_store()
    seg_ids = [r["id"] for r in db.q("SELECT id FROM segments WHERE source_id=?", (source_id,))]
    vs.delete_segments(seg_ids)
    vs.delete_titles([source_id])
    db.x("DELETE FROM category_items WHERE item_kind='source' AND item_id=?", (source_id,))
    db.x("DELETE FROM pdf_highlights WHERE source_id=?", (source_id,))
    db.x("DELETE FROM sources WHERE id=?", (source_id,))
    # 原件清理：canonical + 暂存 + 各笔记目录副本（按 sha256 识别，用户改名也清得掉）
    try:
        attachments.cleanup_source_files(source_id, ref_notes, file_rows, chash)
    except Exception as e:
        log.warning("attachment cleanup failed %s: %s", source_id, e)
    try:
        from app.sync import sidecar

        sidecar.delete_source(source_id)
    except Exception as e:
        # sidecar 清理是 best-effort：主库已删，残留文件只占磁盘不影响一致性
        log.debug("sidecar cleanup after delete failed %s: %s", source_id, e)
    db.record_event(actor, "source-deleted", source_id)


def merge_sources(source_id: str, duplicate_of: str, actor: str = "user") -> dict:
    """把 duplicate_of 的片段并入本来源（去重合并）。Web 与 MCP 共用。"""
    from app.notes import service as note_service

    src, dst = (
        db.one("SELECT id FROM sources WHERE id=?", (source_id,)),
        db.one("SELECT id FROM sources WHERE id=?", (duplicate_of,)),
    )
    if not src or not dst or src["id"] == dst["id"]:
        raise ValueError("invalid merge")
    # 原件信息在删库前取好；受影响的笔记改写后要补齐 dst 的附件副本
    src_files = db.q("SELECT * FROM source_files WHERE source_id=?", (source_id,))
    src_chash = (db.one("SELECT dedup_key FROM sources WHERE id=?", (source_id,)) or {}).get("dedup_key") or ""
    ref_notes = [
        r["id"]
        for r in db.q(
            "SELECT n.id FROM notes n, json_each(COALESCE(NULLIF(n.source_ids, ''), '[]')) je WHERE je.value = ?",
            (source_id,),
        )
    ]
    from app.notes import attachments

    note_service.rewrite_source_refs(src["id"], dst["id"])
    for nid in ref_notes:
        with contextlib.suppress(Exception):
            attachments.ensure_note_attachments(nid)
    n = reindex_source(dst["id"])
    db.x("DELETE FROM category_items WHERE item_kind='source' AND item_id=?", (src["id"],))
    db.x("DELETE FROM pdf_highlights WHERE source_id=?", (src["id"],))
    db.x("DELETE FROM sources WHERE id=?", (src["id"],))
    try:
        attachments.cleanup_source_files(source_id, ref_notes, src_files, src_chash)
    except Exception as e:
        log.warning("attachment cleanup after merge failed %s: %s", source_id, e)
    try:
        from app.sync import sidecar

        sidecar.delete_source(src["id"])
    except Exception as e:
        log.debug("sidecar cleanup after merge failed %s: %s", source_id, e)
    db.record_event(actor, "merge-sources", dst["id"], {"merged": src["id"], "segments": n})
    return {"merged_into": dst["id"], "reindexed": n}
