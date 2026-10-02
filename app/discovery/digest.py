"""每日雷达：抓取 → 按画像打分 → TL;DR + why-you + 迷你 BibTeX → 推荐记录。反馈闭环更新画像。"""

from __future__ import annotations

import logging
import re

from app.agents.prompts import TLDR_SYS, WHY_YOU_SYS
from app.config import settings
from app.core import db, llm, tasks, util
from app.discovery import profile
from app.discovery import sources as srcs

log = logging.getLogger("kb.digest")


def _tokens(t: str) -> list[str]:
    return [w for w in re.findall(r"[a-zA-Z]{3,}|[\u4e00-\u9fff]{2,4}", (t or "").lower())]


def score_papers(papers: list[dict], prof: dict) -> list[dict]:
    kws = [k.lower() for k in prof["keywords"] + prof["pinned"]]
    bl = [b.lower() for b in prof["blacklist"] if b]
    out = []
    for p in papers:
        text = f"{p.get('title','')} {p.get('abstract','')}".lower()
        if any(b and b in text for b in bl):
            continue
        s = 0.0
        for k in kws:
            if k and k in text:
                s += 1.5 if k in prof["pinned"] else 1.0
        toks = set(_tokens(text))
        s += sum(1 for k in prof["short"] if k.lower() in toks) * 0.3  # 短期兴趣加权
        out.append({**p, "score": round(s, 3)})
    out.sort(key=lambda x: -x["score"])
    return out


def _upsert_paper(p: dict) -> str:
    row = db.one("SELECT id FROM papers WHERE external_id=?", (p["external_id"],))
    if row:
        db.x("UPDATE papers SET title=?, authors=?, abstract=?, url=?, pdf_url=?, venue=?, published=?, meta=? WHERE id=?",
             (p.get("title", ""), p.get("authors", ""), p.get("abstract", ""), p.get("url", ""),
              p.get("pdf_url", ""), p.get("venue", ""), p.get("published", ""),
              util.dumps({"category": p.get("category", "")}), row["id"]))
        return row["id"]
    pid = util.new_id("p_")
    db.x(
        "INSERT INTO papers(id, external_id, origin, title, authors, abstract, url, pdf_url, venue, published, meta) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        (pid, p["external_id"], p.get("origin", "arxiv"), p.get("title", ""), p.get("authors", ""),
         p.get("abstract", ""), p.get("url", ""), p.get("pdf_url", ""), p.get("venue", ""),
         p.get("published", ""), util.dumps({"category": p.get("category", "")})),
    )
    return pid


def _llr(system: str, user: str) -> str:
    try:
        return (llm.get_cheap().chat([{"role": "system", "content": system}, {"role": "user", "content": user}],
                                     temperature=0.2).content or "").strip()
    except Exception as e:
        log.debug("LLR degraded (llm unavailable): %s", e)
        return ""


def run(papers: list[dict] | None = None, job_id: str = "") -> dict:
    def prog(p: float, msg: str = "") -> None:
        if job_id:
            tasks.set_progress(job_id, p, msg)

    prog(0.1, "构建兴趣画像")
    prof = profile.build_profile()
    if papers is None:
        prog(0.2, "抓取 arXiv")
        try:
            papers = srcs.fetch_all(settings.arxiv_categories, settings.arxiv_daily_limit)
        except Exception as e:
            db.x("INSERT INTO digest_runs(id, ts, count, profile_version, log) VALUES (?,?,?,?,?)",
                 (util.new_id("run_"), util.utcnow(), 0, prof["version"], f"fetch failed: {e}"))
            return {"run_id": "", "count": 0, "error": str(e), "profile_version": prof["version"]}

    scored = score_papers(papers, prof)
    top = scored[: settings.digest_size]
    run_id = util.new_id("run_")
    prog(0.5, f"生成 {len(top)} 条摘要")
    for p in top:
        pid = _upsert_paper(p)
        tldr = _llr(TLDR_SYS, f"TITLE: {p.get('title','')}\nABSTRACT: {p.get('abstract','')[:600]}")
        why = _llr(WHY_YOU_SYS, f"TITLE: {p.get('title','')}\nNOTES: {', '.join(prof['keywords'][:8])}")
        db.x(
            "INSERT INTO recommendations(id, run_id, paper_id, score, reasons, note_id, status, feedback, ts) "
            "VALUES (?,?,?,?,?,?, 'pushed', ?, ?)",
            (util.new_id("rec_"), run_id, pid, p.get("score", 0),
             util.dumps({"tldr": tldr, "why_you": why}), "", "{}", util.utcnow()),
        )
    db.x("INSERT INTO digest_runs(id, ts, count, profile_version, log) VALUES (?,?,?,?,?)",
         (run_id, util.utcnow(), len(top), prof["version"], "; ".join(srcs.LAST_SOURCE_FAILURES)))
    prog(0.95, "推送")
    if top:
        try:
            from app import push

            body = "\n".join(f"- {p['title']}（{p.get('score', 0)}）" for p in top[:8])
            push.send(f"每日雷达 {len(top)} 篇", body)
        except Exception as e:
            log.warning("feishu push failed: %s", e)
    prog(1.0, "完成")
    return {"run_id": run_id, "count": len(top), "profile_version": prof["version"]}


def latest(limit: int = 20) -> dict:
    run = db.one("SELECT * FROM digest_runs ORDER BY ts DESC LIMIT 1")
    if not run:
        return {"run": None, "items": [], "profile": profile.get()}
    rows = db.q(
        "SELECT r.*, p.title, p.authors, p.abstract, p.url, p.pdf_url, p.published "
        "FROM recommendations r JOIN papers p ON p.id=r.paper_id WHERE r.run_id=? ORDER BY r.score DESC LIMIT ?",
        (run["id"], limit),
    )
    items = []
    for r in rows:
        reasons = util.jloads(r["reasons"], {})
        items.append({**r, "tldr": reasons.get("tldr", ""), "why_you": reasons.get("why_you", "")})
    return {"run": run, "items": items, "profile": profile.get()}


def history(limit: int = 30) -> list[dict]:
    return db.q(
        "SELECT r.id, r.run_id, r.paper_id, r.status, r.score, p.title, r.ts "
        "FROM recommendations r JOIN papers p ON p.id=r.paper_id ORDER BY r.ts DESC LIMIT ?",
        (limit,),
    )


def feedback(rec_id: str, status: str, terms: list[str] | None = None, note: str = "") -> dict:
    if status not in {"read", "noted", "ignored", "blacklisted", "pinned", "pushed"}:
        raise ValueError("bad status")
    db.x("UPDATE recommendations SET status=?, feedback=? WHERE id=?",
         (status, util.dumps({"terms": terms or [], "note": note}), rec_id))
    db.record_event("user", "digest-feedback", rec_id, {"status": status, "terms": terms or []})
    profile.build_profile()
    return {"ok": True}
