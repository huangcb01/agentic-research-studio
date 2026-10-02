"""Deep Research（按需，框架内重实现）：

分解子问题 → 迭代检索（本地库 + arXiv，S2 可选）→ 去重入库 → 读片段 →
带引用综合成报告笔记（type=research）。引用落盘前做硬校验（只保留真实存在的片段锚点）。
进度通过 tasks 日志流式可见。
"""

from __future__ import annotations

import json
import logging
import re

from app.agents.prompts import RESEARCH_DECOMPOSE_SYS, RESEARCH_SKIM_SYS, RESEARCH_SYNTH_SYS
from app.config import settings
from app.core import db, llm, netguard, util
from app.ingest import pipeline
from app.notes import service

log = logging.getLogger("kb.research")

ANCHOR_RE = re.compile(r"\[\[@src:([A-Za-z0-9_\-]+)#(\d+)\]\]")


def start(question: str) -> str:
    run_id = util.new_id("rs_")
    db.x("INSERT INTO research_runs(id, question, status, created_at) VALUES (?,?,?,?)",
         (run_id, question, "running", util.utcnow()))
    return run_id


def _log(run_id: str, line: str, job_id: str = "", progress: float | None = None) -> None:
    db.x("UPDATE research_runs SET log=log || ? WHERE id=?", (f"\n{line}", run_id))
    if job_id and progress is not None:
        from app.core import tasks

        tasks.set_progress(job_id, progress, line)


def _decompose(question: str, job_id: str = "") -> list[str]:
    res = llm.get_strong().chat(
        [{"role": "system", "content": RESEARCH_DECOMPOSE_SYS}, {"role": "user", "content": f"QUESTION: {question}"}],
        temperature=0.3,
    )
    try:
        data = json.loads(res.content or "{}")
        subs = [s.strip() for s in data.get("subquestions", []) if s.strip()]
    except json.JSONDecodeError:
        subs = []
    return subs[: settings.research_subq] or [question]


def _local_segments(query: str, k: int = 5) -> list[dict]:
    from app.qa import retrieval

    try:
        return retrieval.search(query, k=k, scope=None)
    except Exception:
        return []


def _remote_papers(subq: str) -> list[dict]:
    from app.discovery.sources import arxiv

    out: list[dict] = []
    try:
        out += arxiv.search(subq, limit=8)
    except Exception as e:
        db.record_event("agent:research", "research-fetch-fail", "", {"subq": subq[:60], "error": str(e)[:150]})
    if settings.s2_api_key:
        try:
            import httpx

            r = httpx.get(
                "https://api.semanticscholar.org/graph/v1/paper/search",
                params={"query": subq, "limit": 8, "fields": "title,abstract,externalIds,openAccessPdf"},
                headers={"x-api-key": settings.s2_api_key},
                timeout=30,
            )
            for p in r.json().get("data", []):
                ext = p.get("externalIds") or {}
                pdf = (p.get("openAccessPdf") or {}).get("url", "")
                if not (ext.get("ArXiv") or pdf):
                    continue
                out.append({
                    "external_id": ext.get("ArXiv") or f"s2:{p.get('paperId', '')}",
                    "title": p.get("title", ""), "authors": "", "abstract": p.get("abstract", ""),
                    "url": f"https://www.semanticscholar.org/paper/{p.get('paperId', '')}",
                    "pdf_url": pdf, "published": "", "venue": "S2", "category": "",
                })
        except Exception as e:
            log.debug("semantic scholar fetch failed (可选来源，跳过): %s", e)
    return out


def _select(papers: list[dict], question: str) -> list[dict]:
    if len(papers) <= 5:
        return papers
    lines = "\n".join(f"ID={p['external_id']}|T={p.get('title','')[:100]}|A={p.get('abstract','')[:160]}" for p in papers)
    res = llm.get_strong().chat(
        [{"role": "system", "content": RESEARCH_SKIM_SYS},
         {"role": "user", "content": f"QUESTION: {question}\nCANDIDATES:\n{lines}"}],
        temperature=0.1,
    )
    try:
        want = set(json.loads(res.content or "{}").get("selected", []))
    except json.JSONDecodeError:
        want = set()
    picked = [p for p in papers if p["external_id"] in want]
    return (picked or papers)[:5]


def _ingest_papers(papers: list[dict], job_id: str = "") -> list[str]:
    """候选论文去重入库，返回新入库的 source_id 列表。"""
    new_ids: list[str] = []
    for p in papers:
        try:
            if p.get("pdf_url"):
                # pdf_url 来自外部 API（S2 等）：fetch_public 首跳 + 每个重定向跳都重新过公网校验（SSRF 护栏）；
                # 被拒时跳过并记事件，不打断整批入库
                try:
                    r = netguard.fetch_public(p["pdf_url"], timeout=90)
                except ValueError:
                    db.record_event("agent:research", "research-ingest-fail", p.get("external_id", ""),
                                    {"error": f"private pdf_url refused: {p['pdf_url'][:120]}"})
                    continue
                data = r.content
            else:
                continue
            res = pipeline.prepare(data, f"{p['external_id']}.pdf", "paper", external_id=p["external_id"], url=p.get("url", ""))
            if "duplicate_of" in res:
                continue
            pipeline.run_ingest(res["source_id"], res["parsed"], job_id="")  # 进度由 research 任务统一汇报
            if p.get("title"):
                db.x("UPDATE sources SET title=?, authors=? WHERE id=?", (p["title"], p.get("authors", ""), res["source_id"]))
            new_ids.append(res["source_id"])
        except Exception as e:
            db.record_event("agent:research", "research-ingest-fail", p.get("external_id", ""), {"error": str(e)[:150]})
    return new_ids


def _synth(question: str, subs: list[str], segs: list[dict]) -> str:
    body = "\n".join(f"SEQ={s.get('seq','?')}|SID={s['source_id']}|T={s['text'][:300]}" for s in segs[:40])
    user = (
        f"TOPIC: {question}\nSUBQUESTIONS:\n"
        + "\n".join(f"- {s}" for s in subs)
        + f"\nSEGMENTS:\n{body or '（无）'}"
    )
    res = llm.get_strong().chat(
        [{"role": "system", "content": RESEARCH_SYNTH_SYS}, {"role": "user", "content": user}], temperature=0.3
    )
    return (res.content or "").strip()


def _verify_anchors(md: str) -> str:
    """只保留指向真实片段的锚点，其余删除（引用硬校验）。"""
    def _ok(m: re.Match) -> str:
        sid, seq = m.group(1), int(m.group(2))
        return m.group(0) if db.one("SELECT id FROM segments WHERE source_id=? AND seq=?", (sid, seq)) else ""

    return ANCHOR_RE.sub(_ok, md)


def run_research(run_id: str, job_id: str = "") -> dict:
    q = db.one("SELECT question FROM research_runs WHERE id=?", (run_id,))
    if not q:
        raise ValueError("unknown research run")
    question = q["question"]

    _log(run_id, "分解子问题", job_id, 0.05)
    subs = _decompose(question, job_id)
    _log(run_id, f"子问题 {len(subs)} 个", job_id, 0.1)

    local_segs: dict[str, dict] = {}
    candidates: dict[str, dict] = {}
    for i, sub in enumerate(subs):
        _log(run_id, f"检索：{sub[:50]}", job_id, 0.1 + 0.3 * (i + 1) / len(subs))
        for s in _local_segments(sub, k=5):
            local_segs[s["segment_id"]] = s
        for p in _remote_papers(sub):
            if p["external_id"] not in candidates and p.get("title"):
                candidates[p["external_id"]] = p
    # 本地已有的同类论文不重复入库
    for p in list(candidates.values()):
        if db.one("SELECT id FROM sources WHERE external_id=? AND external_id!=''", (p["external_id"],)):
            candidates.pop(p["external_id"])

    _log(run_id, f"候选论文 {len(candidates)} 篇，筛选并入库", job_id, 0.45)
    picked = _select(list(candidates.values()), question)
    new_ids = _ingest_papers(picked, job_id)
    _log(run_id, f"新入库 {len(new_ids)} 篇", job_id, 0.7)

    # 汇总片段：新来源全量（每源前 20 段）+ 本地检索命中
    segs = list(local_segs.values())
    seen = {s["segment_id"] for s in segs}
    for sid in new_ids:
        for s in db.q("SELECT id, source_id, seq, text FROM segments WHERE source_id=? ORDER BY seq LIMIT 20", (sid,)):
            s["segment_id"] = s["id"]
            if s["id"] not in seen:
                segs.append(s)
                seen.add(s["id"])

    _log(run_id, "综合成报告", job_id, 0.85)
    md_body = _verify_anchors(_synth(question, subs, segs))
    title = f"研究：{question[:48]}"
    now = util.utcnow()
    fm = (
        f"---\ntitle: {title}\ntype: research\nsource_ids: [{', '.join(new_ids)}]\ncategory: \n"
        f"tags: [研究, research]\nexternal_id: \ncreated: {now}\nupdated: {now}\n---\n\n"
    )
    note_id = service.create_note(title, new_ids, note_type="research")
    service.persist_note(note_id, fm + md_body + "\n", "agent:research")
    db.x("UPDATE research_runs SET status='done', note_id=?, finished_at=? WHERE id=?", (note_id, util.utcnow(), run_id))
    db.record_event("agent:research", "research-done", note_id, {"question": question[:80], "new_sources": new_ids})
    _log(run_id, "完成", job_id, 1.0)
    return {"run_id": run_id, "note_id": note_id, "new_sources": new_ids, "subquestions": subs}


def mark_failed(run_id: str, err: str) -> None:
    db.x("UPDATE research_runs SET status='failed', finished_at=?, log=log || ? WHERE id=?",
         (util.utcnow(), f"\n错误：{err[:300]}", run_id))
