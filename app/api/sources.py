"""来源（材料）API：上传 / URL / arXiv 入库，列表 / 详情 / 片段 / BibTeX / 合并 / 删除。"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from concurrent.futures import ThreadPoolExecutor

import httpx
from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse

from app.core import db, netguard, tasks, util
from app.ingest import pipeline
from app.notes import bibtex

router = APIRouter()

log = logging.getLogger("kb.api.sources")

MAX_UPLOAD_BYTES = 200 * 1024 * 1024

# CPU 密集解析专用线程池：不占 loop 默认池（其线程名 asyncio_*，且会与 run_in_executor 的其他任务混跑），
# 线程名 ThreadPoolExecutor-*，便于从线程 dump 里识别上传解析负载
_parse_pool = ThreadPoolExecutor(max_workers=4)


def _submit(source_id: str, parsed) -> str:
    return tasks.submit("ingest", pipeline.run_ingest, source_id, parsed, agent="ingest")


def _assert_public_url(url: str) -> None:
    """薄封装：真正校验在 core.netguard（统一 SSRF 护栏），这里只把 ValueError 转成 HTTP 400。"""
    try:
        netguard.assert_public_url(url)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


def _fetch_public(url: str) -> httpx.Response:
    """薄封装：手动重定向循环 + 逐跳公网校验已下沉 netguard.fetch_public，这里只把 ValueError 转成 HTTP 400。"""
    try:
        return netguard.fetch_public(url)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@router.post("/upload")
async def upload(file: UploadFile = File(...), source_type: str = Form(""), external_id: str = Form("")):
    buf = bytearray()
    while chunk := await file.read(1024 * 1024):
        buf += chunk
        if len(buf) > MAX_UPLOAD_BYTES:
            raise HTTPException(413, f"file too large (limit {MAX_UPLOAD_BYTES // 1024 // 1024}MB)")
    if not buf:
        raise HTTPException(400, "empty file")
    try:
        # CPU 密集解析（PDF/PPTX 等）放解析线程池，避免大文件上传阻塞事件循环
        res = await asyncio.get_running_loop().run_in_executor(
            _parse_pool, pipeline.prepare, bytes(buf), file.filename or "upload.bin", source_type, external_id
        )
    except Exception as e:
        raise HTTPException(400, f"解析失败: {e}") from e
    if "duplicate_of" in res:
        return res
    job_id = _submit(res["source_id"], res["parsed"])
    return {**{k: v for k, v in res.items() if k != "parsed"}, "job_id": job_id, "status": "processing"}


@router.post("/url")
def add_url(body: dict):
    url = (body.get("url") or "").strip()
    if not url:
        raise HTTPException(400, "url required")
    _assert_public_url(url)
    try:
        r = _fetch_public(url)
    except HTTPException:
        raise  # 公网校验 / 重定向校验的 400 原样透出，不包成 502
    except Exception as e:
        raise HTTPException(502, f"download failed: {e}") from e
    ct = r.headers.get("content-type", "")
    filename = (url.split("/")[-1] or "page")[:120]
    stype = "pdf" if ct.startswith("application/pdf") or filename.endswith(".pdf") else "text"
    res = pipeline.prepare(r.content, filename, stype, url=url)
    if "duplicate_of" in res:
        return res
    job_id = _submit(res["source_id"], res["parsed"])
    return {**{k: v for k, v in res.items() if k != "parsed"}, "job_id": job_id, "status": "processing"}


@router.post("/arxiv")
def add_arxiv(body: dict):
    aid = re.sub(r"(?i)^arxiv:", "", (body.get("arxiv_id") or body.get("id") or "").strip())
    aid = re.sub(r"v\d+$", "", aid)
    if not aid:
        raise HTTPException(400, "arxiv_id required")
    # 该论文已有入库失败（failed）的来源 → 直接重试，不再重新下载 PDF
    existing = db.one("SELECT id, status FROM sources WHERE external_id=?", (aid,))
    if existing and existing["status"] == "failed":
        jid = pipeline.retry_ingest(existing["id"])
        return {"source_id": existing["id"], "job_id": jid, "status": "processing", "retried": True}
    try:
        # 元数据（尽力而为）
        title, authors = "", ""
        try:
            import xml.etree.ElementTree as ET

            meta = httpx.get(f"https://export.arxiv.org/api/query?id_list={aid}", timeout=30).text
            ns = {"a": "http://www.w3.org/2005/Atom"}
            e = ET.fromstring(meta).find("a:entry", ns)
            if e is not None:
                title = " ".join((e.findtext("a:title", default="", namespaces=ns) or "").split())
                authors = "; ".join(a.findtext("a:name", default="", namespaces=ns) for a in e.findall("a:author", ns))
        except Exception as e:
            log.debug("arxiv metadata fetch failed (best-effort, 标题/作者留空): %s", e)
        pdf = httpx.get(f"https://export.arxiv.org/pdf/{aid}", timeout=90, follow_redirects=True)
        pdf.raise_for_status()
    except Exception as e:
        raise HTTPException(502, f"arxiv fetch failed: {e}") from e
    res = pipeline.prepare(pdf.content, f"{aid}.pdf", "paper", external_id=aid, url=f"https://arxiv.org/abs/{aid}")
    if title:
        db.x("UPDATE sources SET title=?, authors=? WHERE id=?", (title, authors, res.get("source_id") or res["duplicate_of"]))
    if "duplicate_of" not in res:
        from app.discovery import versiontrack

        versiontrack.ensure_version_meta(res["source_id"], aid)
    if "duplicate_of" in res:
        return res
    job_id = _submit(res["source_id"], res["parsed"])
    return {**{k: v for k, v in res.items() if k != "parsed"}, "job_id": job_id, "status": "processing"}


@router.get("")
def list_sources(q: str = "", category_id: str = "", limit: int = 200, offset: int = 0):
    conds, args = [], []
    if q:
        conds.append("(title LIKE ? OR authors LIKE ?)")
        args += [f"%{q}%", f"%{q}%"]
    where = (" WHERE " + " AND ".join(conds)) if conds else ""
    rows = db.q(f"SELECT * FROM sources{where} ORDER BY created_at DESC LIMIT ? OFFSET ?", (*args, limit, offset))
    ids = tuple(r["id"] for r in rows)
    notes_by_id: dict[str, dict] = {}
    cats_by_id: dict[str, list[str]] = {}
    segs_by_id: dict[str, int] = {}
    if ids:
        ph = ",".join("?" * len(ids))
        # note：引用该来源的最近一条笔记（json_each 展开后按 updated_at 降序，Python 去重取首条）
        for n in db.q(
            "SELECT n.id, n.title, n.status, je.value AS sid, n.updated_at "
            f"FROM notes n, json_each(COALESCE(NULLIF(n.source_ids, ''), '[]')) je WHERE je.value IN ({ph}) "
            "ORDER BY n.updated_at DESC",
            ids,
        ):
            if n["sid"] not in notes_by_id:
                notes_by_id[n["sid"]] = {"id": n["id"], "title": n["title"], "status": n["status"]}
        for c in db.q(
            "SELECT ci.item_id AS sid, c.name "
            f"FROM category_items ci JOIN categories c ON c.id=ci.category_id "
            f"WHERE ci.item_kind='source' AND ci.item_id IN ({ph}) ORDER BY ci.rowid",
            ids,
        ):
            cats_by_id.setdefault(c["sid"], []).append(c["name"])
        for s in db.q(f"SELECT source_id, COUNT(*) AS c FROM segments WHERE source_id IN ({ph}) GROUP BY source_id", ids):
            segs_by_id[s["source_id"]] = s["c"]
    out = []
    for r in rows:
        out.append({
            **r,
            "note": notes_by_id.get(r["id"]),
            "categories": cats_by_id.get(r["id"], []),
            "n_segments": segs_by_id.get(r["id"], 0),
        })
    return {"sources": out}


def _note_for_source(source_id: str) -> dict | None:
    """单条 SQL 经 notes.source_ids 列（json_each）取最近更新的笔记，替代逐笔记读文件解析。"""
    return db.one(
        "SELECT n.id, n.title, n.status FROM notes n, json_each(COALESCE(NULLIF(n.source_ids, ''), '[]')) je "
        "WHERE je.value = ? ORDER BY n.updated_at DESC LIMIT 1",
        (source_id,),
    )


def _seg_count(source_id: str) -> int:
    r = db.one("SELECT COUNT(*) c FROM segments WHERE source_id=?", (source_id,))
    return r["c"] if r else 0


@router.get("/{source_id}")
def get_source(source_id: str):
    r = db.one("SELECT * FROM sources WHERE id=?", (source_id,))
    if not r:
        raise HTTPException(404, "source not found")
    files = db.q("SELECT * FROM source_files WHERE source_id=? ORDER BY version", (source_id,))
    note = _note_for_source(source_id)
    r = {**r, "files": files, "note": note, "n_segments": _seg_count(source_id)}
    return r


@router.get("/{source_id}/bibtex")
def get_bibtex(source_id: str, refresh: bool = False):
    if not db.one("SELECT id FROM sources WHERE id=?", (source_id,)):
        raise HTTPException(404, "source not found")
    return {"bibtex": bibtex.resolve(source_id, refresh=refresh)}


@router.get("/{source_id}/segments")
def get_segments(source_id: str, limit: int = 500, offset: int = 0):
    return {"segments": db.q("SELECT * FROM segments WHERE source_id=? ORDER BY seq LIMIT ? OFFSET ?", (source_id, limit, offset))}


@router.get("/{source_id}/segments/{seq}")
def get_segment(source_id: str, seq: int):
    row = db.one("SELECT * FROM segments WHERE source_id=? AND seq=?", (source_id, seq))
    if not row:
        raise HTTPException(404, "segment not found")
    return row


@router.put("/{source_id}/segments/{seq}")
def edit_segment(source_id: str, seq: int, body: dict):
    """逐段纠错：修改解析出的片段文本并重嵌入向量。"""
    if not db.one("SELECT id FROM sources WHERE id=?", (source_id,)):
        raise HTTPException(404, "source not found")
    try:
        segment_id = pipeline.edit_segment_text(source_id, seq, body.get("text", ""))
    except ValueError as e:
        raise HTTPException(404 if "not found" in str(e) else 400, str(e)) from e
    return {"ok": True, "segment_id": segment_id}


@router.get("/{source_id}/file")
def get_file(source_id: str, inline: bool = False):
    from app.notes import attachments

    # 记录路径缺失时按 sha256 自愈（用户在磁盘上改了附件名也能取到）
    resolved = attachments.resolve_file(source_id)
    if not resolved:
        has_row = db.one("SELECT 1 FROM source_files WHERE source_id=?", (source_id,))
        raise HTTPException(404 if not has_row else 410,
                            "no file" if not has_row else "raw file missing (re-upload or resync)")
    f, p = resolved
    if inline:
        mt = "application/pdf" if (f["filename"] or "").lower().endswith(".pdf") else None
        return FileResponse(p, media_type=mt)
    return FileResponse(p, filename=f["filename"])


@router.post("/{source_id}/merge")
def merge(source_id: str, body: dict):
    """把 duplicate_of 的片段并入本来源（去重合并）。"""
    target = str(body.get("duplicate_of") or "")
    if not target:
        raise HTTPException(400, "invalid merge")
    try:
        return pipeline.merge_sources(source_id, target)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@router.post("/translate")
def translate(body: dict):
    """划词翻译：术语 → 中文（glossary 缓存保证全库译法一致）。"""
    from app.agents.prompts import TRANSLATE_SYS
    from app.core import llm

    text = (body.get("text") or "").strip()
    if not text:
        raise HTTPException(400, "text required")
    norm = re.sub(r"\s+", " ", text)
    hit = db.one("SELECT translation FROM glossary WHERE term=? AND lang='zh'", (norm,))
    if hit and hit["translation"]:
        return {"zh": hit["translation"], "cached": True}
    user = json.dumps(
        {"term": text, "instruction": "翻译成准确中文（附原词），只输出 JSON {\"translation\": \"中文（原词）\"}"},
        ensure_ascii=False,
    )
    res = llm.get_strong().chat(
        [{"role": "system", "content": TRANSLATE_SYS}, {"role": "user", "content": user}], temperature=0.1
    )
    zh = ""
    try:
        zh = (json.loads(res.content or "{}").get("translation") or "").strip()
    except json.JSONDecodeError:
        zh = (res.content or "").strip()
    if not zh:
        zh = text
    db.x(
        "INSERT OR REPLACE INTO glossary(id, term, translation, lang, ts) VALUES (?,?,?,?,?)",
        (util.new_id("gl_"), norm, zh, "zh", util.utcnow()),
    )
    db.record_event("user", "translate", norm, {"zh": zh[:60]})
    return {"zh": zh, "cached": False}


@router.get("/{source_id}/highlights")
def list_highlights(source_id: str):
    if not db.one("SELECT id FROM sources WHERE id=?", (source_id,)):
        raise HTTPException(404, "source not found")
    rows = db.q("SELECT * FROM pdf_highlights WHERE source_id=? ORDER BY page, ts", (source_id,))
    return {"highlights": rows}


@router.post("/{source_id}/highlights")
def add_highlight(source_id: str, body: dict):
    """片段级划词高亮（可挂到一条笔记 note_id，作为人工锚点）。"""
    if not db.one("SELECT id FROM sources WHERE id=?", (source_id,)):
        raise HTTPException(404, "source not found")
    try:
        seq = int(body.get("seq", -1))
    except (TypeError, ValueError):
        raise HTTPException(400, "seq required") from None
    seg = db.one("SELECT * FROM segments WHERE source_id=? AND seq=?", (source_id, seq))
    if not seg:
        raise HTTPException(404, "segment not found")
    # 幂等切换：已高亮则取消，否则新增
    existing = db.one("SELECT id FROM pdf_highlights WHERE source_id=? AND seq=?", (source_id, seq))
    if existing:
        db.x("DELETE FROM pdf_highlights WHERE id=?", (existing["id"],))
        db.record_event("user", "highlight-removed", source_id, {"seq": seq})
        return {"id": "", "highlighted": False}
    loc = util.jloads(seg["locator"], {})
    hid = util.new_id("hl_")
    db.x(
        "INSERT INTO pdf_highlights(id, source_id, page, quad, text, note_id, seq, ts) VALUES (?,?,?,?,?,?,?,?)",
        (hid, source_id, int(loc.get("page", 0) or 0), "[]",
         (body.get("text") or seg["text"] or "")[:500], body.get("note_id", ""), seq, util.utcnow()),
    )
    db.record_event("user", "highlight", source_id, {"seq": seq, "note_id": body.get("note_id", "")})
    return {"id": hid, "highlighted": True}


@router.delete("/{source_id}")
def delete_source(source_id: str):
    if not db.one("SELECT id FROM sources WHERE id=?", (source_id,)):
        raise HTTPException(404, "source not found")
    pipeline.delete_source(source_id)
    return {"deleted": source_id}


@router.post("/{source_id}/retry")
def retry_ingest_api(source_id: str):
    """失败/parsing 来源一键重跑：重解析 raw → 重跑入库链路（复用既有笔记，不重复建笔记）。"""
    if not db.one("SELECT id FROM sources WHERE id=?", (source_id,)):
        raise HTTPException(404, "unknown source")
    from app.notes import attachments

    if not db.one("SELECT 1 FROM source_files WHERE source_id=?", (source_id,)):
        raise HTTPException(400, "no raw file to reparse")
    if not attachments.resolve_file(source_id):
        raise HTTPException(400, "raw file missing (re-upload first)")
    # 重跑幂等性由 _store_segments 的 INSERT OR REPLACE 保证（FTS 触发器/向量 upsert 同步幂等），
    # 这里不做预清理：预清理会在 job 中途失败时留下"段已删、新段未写"的更差状态
    try:
        jid = pipeline.retry_ingest(source_id)
    except ValueError as e:
        # 理论上上面已校验过，这里只兜住并发竞态（来源在间隙被删 / raw 被移走）
        raise HTTPException(404 if "unknown source" in str(e) else 400, str(e)) from e
    return {"job_id": jid, "status": "processing"}
