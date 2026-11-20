"""每日雷达：抓取 → 按画像打分 → TL;DR + why-you + 迷你 BibTeX → 推荐记录。反馈闭环更新画像。"""

from __future__ import annotations

import logging
import re

from app.agents.prompts import PAPER_QA_SYS, TLDR_SYS, WHY_YOU_SYS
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
    avoid = [b.lower() for b in prof.get("avoid", []) if b]
    out = []
    for p in papers:
        text = f"{p.get('title','')} {p.get('abstract','')}".lower()
        if any(b and b in text for b in bl):
            continue
        s = 0.0
        for k in kws:
            if k and k in text:
                s += 1.5 if k in prof["pinned"] else 1.0
        # 「忽略」降低相似论文分数；只有「拉黑」才在上面直接排除。
        s -= min(3.0, sum(1.0 for k in avoid if k in text))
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
    fetched_from_source = papers is None
    source_failures: list[str] = []
    if papers is None:
        prog(0.2, "抓取 arXiv")
        try:
            papers = srcs.fetch_all(settings.arxiv_categories, settings.arxiv_daily_limit)
        except Exception as e:
            source_failures = [f"arxiv: {e}"]
            papers = []
        source_failures.extend(srcs.LAST_SOURCE_FAILURES)
        if source_failures and not papers:
            run_id = util.new_id("run_")
            failure_log = "; ".join(dict.fromkeys(source_failures))
            db.x("INSERT INTO digest_runs(id, ts, count, profile_version, log) VALUES (?,?,?,?,?)",
                 (run_id, util.utcnow(), 0, prof["version"], failure_log))
            prog(1.0, f"抓取失败：{failure_log[:160]}")
            return {"run_id": run_id, "count": 0, "degraded": True,
                    "error": failure_log, "profile_version": prof["version"]}

    # 同一论文只进入一次推荐流；重复运行没有新增论文时只记录一次空运行，不重复推送。
    seen_external = {
        r["external_id"]
        for r in db.q(
            "SELECT DISTINCT p.external_id FROM recommendations r JOIN papers p ON p.id=r.paper_id "
            "LEFT JOIN sources s ON s.external_id=p.external_id "
            "WHERE p.external_id != '' AND ("
            "r.status IN ('ignored','read','noted','blacklisted','pinned') "
            "OR s.status IN ('ready','processing','parsing')"
            ")"
        )
    }
    fresh = [p for p in papers if p.get("external_id") and p.get("external_id") not in seen_external]
    scored = score_papers(fresh, prof)
    top = scored[: settings.digest_size]
    run_id = util.new_id("run_")
    prog(0.5, f"生成 {len(top)} 条摘要")
    rec_ids: list[str] = []
    for p in top:
        pid = _upsert_paper(p)
        tldr = _llr(TLDR_SYS, f"TITLE: {p.get('title','')}\nABSTRACT: {p.get('abstract','')[:600]}")
        why = _llr(WHY_YOU_SYS, f"TITLE: {p.get('title','')}\nNOTES: {', '.join(prof['keywords'][:8])}")
        rec_id = util.new_id("rec_")
        db.x(
            "INSERT INTO recommendations(id, run_id, paper_id, score, reasons, note_id, status, feedback, ts) "
            "VALUES (?,?,?,?,?,?, 'new', ?, ?)",
            (rec_id, run_id, pid, p.get("score", 0),
             util.dumps({"tldr": tldr, "why_you": why}), "", "{}", util.utcnow()),
        )
        rec_ids.append(rec_id)
    # 图像提取在独立 worker 中预取；雷达主任务不等待 PDF 下载，用户展开时通常已有缓存。
    if rec_ids and fetched_from_source:
        try:
            from app.workers import base

            for rec_id in rec_ids[: settings.radar_figure_prefetch_limit]:
                base.launch("radar-figures", "--rec-id", rec_id, agent="radar-figures")
        except Exception as e:
            log.warning("figure prefetch launch failed: %s", e)
    run_log = "; ".join(dict.fromkeys(source_failures or srcs.LAST_SOURCE_FAILURES))
    db.x("INSERT INTO digest_runs(id, ts, count, profile_version, log) VALUES (?,?,?,?,?)",
         (run_id, util.utcnow(), len(top), prof["version"], run_log))
    prog(0.95, "推送")
    if top:
        try:
            from app import push

            body = "\n".join(f"- {p['title']}（{p.get('score', 0)}）" for p in top[:8])
            pushed = push.send(f"每日论文雷达 {len(top)} 篇", body)
            sent = pushed.get("sent", []) if isinstance(pushed, dict) else []
            if sent and rec_ids:
                marks = ",".join("?" * len(rec_ids))
                db.x(f"UPDATE recommendations SET status='pushed' WHERE id IN ({marks})", tuple(rec_ids))
        except Exception as e:
            log.warning("feishu push failed: %s", e)
    prog(1.0, "完成")
    return {"run_id": run_id, "count": len(top), "degraded": bool(run_log), "profile_version": prof["version"]}


def latest(limit: int = 20) -> dict:
    run = db.one("SELECT * FROM digest_runs ORDER BY ts DESC LIMIT 1")
    if not run:
        return {"run": None, "items": [], "profile": profile.get()}
    current_profile = profile.get()
    display_run = run
    stale = False
    if int(run.get("count") or 0) == 0:
        previous = db.one("SELECT * FROM digest_runs WHERE count > 0 ORDER BY ts DESC LIMIT 1")
        if previous:
            display_run = previous
            stale = True
    rows = db.q(
        "SELECT r.*, p.title, p.authors, p.abstract, p.url, p.pdf_url, p.published, "
        "p.external_id, s.id AS source_id, s.status AS source_status "
        "FROM recommendations r JOIN papers p ON p.id=r.paper_id "
        "LEFT JOIN sources s ON s.external_id = p.external_id "
        "WHERE r.run_id=? ORDER BY r.score DESC LIMIT ?",
        (display_run["id"], limit),
    )
    items = []
    for r in rows:
        reasons = util.jloads(r["reasons"], {})
        items.append({**r, "tldr": reasons.get("tldr", ""), "why_you": reasons.get("why_you", ""),
                      "ingested": r["source_status"] if r.get("source_id") else ""})
    stale_profile = stale and int(display_run.get("profile_version") or 0) != int(current_profile.get("version") or 0)
    return {
        "run": run,
        "items": items,
        "stale": stale,
        "degraded": bool((run.get("log") or "").strip()),
        "stale_profile": stale_profile,
        "items_run": display_run,
        "profile": current_profile,
    }


def history(limit: int = 30) -> list[dict]:
    return db.q(
        "SELECT r.id, r.run_id, r.paper_id, r.status, r.score, p.title, r.ts "
        "FROM recommendations r JOIN papers p ON p.id=r.paper_id ORDER BY r.ts DESC LIMIT ?",
        (limit,),
    )


def feedback(rec_id: str, status: str, terms: list[str] | None = None, note: str = "") -> dict:
    if status not in {"new", "read", "noted", "ignored", "blacklisted", "pinned", "pushed"}:
        raise ValueError("bad status")
    auto_terms = False
    if not terms and status in {"ignored", "blacklisted"}:
        row = db.one("SELECT p.title, p.abstract FROM recommendations r JOIN papers p ON p.id=r.paper_id WHERE r.id=?", (rec_id,))
        if row:
            terms = profile.feedback_terms(row.get("title") or "", row.get("abstract") or "")
            auto_terms = True
    db.x("UPDATE recommendations SET status=?, feedback=? WHERE id=?",
         (status, util.dumps({"terms": terms or [], "auto_terms": auto_terms, "note": note}), rec_id))
    db.record_event("user", "digest-feedback", rec_id, {"status": status, "terms": terms or []})
    # 反馈读取时会动态计算 blacklist；画像的论文范围没有变化，不能在点击反馈的
    # 同步请求里触发昂贵的 LLM 画像重建，否则「忽略」会被大模型延迟阻塞。
    return {"ok": True}


# ---------------- 论文多轮问答（论文雷达页原地追问，判断是否值得入库） ----------------

_PAPER_QA_HISTORY_MAX = 10  # 只带最近 N 条历史进上下文，控制 token 与成本


def _paper_context(rec_id: str, question: str) -> dict:
    """取推荐对应论文的标题/摘要；若已入库，再按问题检索其全文片段。"""
    row = db.one(
        """SELECT p.title, p.authors, p.abstract, p.external_id, s.id AS source_id
           FROM recommendations r
           JOIN papers p ON p.id = r.paper_id
           LEFT JOIN sources s ON s.external_id = p.external_id AND s.status = 'ready'
           WHERE r.id = ?""", (rec_id,))
    if not row:
        raise ValueError("recommendation not found")
    ctx = {"title": row["title"] or "", "authors": row["authors"] or "",
           "abstract": row["abstract"] or "", "source_id": row.get("source_id") or ""}
    if ctx["source_id"]:
        try:
            from app.qa import retrieval
            hits = retrieval.search(f"{ctx['title']} {question}", k=6,
                                    scope={"source_ids": [ctx["source_id"]]})
            ctx["segments"] = [f"[{h.get('heading_path') or ''}] {h['text'][:400]}" for h in hits]
        except Exception as e:
            log.debug("paper QA full-text context degraded: %s", e)
            ctx["segments"] = []
    else:
        ctx["segments"] = []
    return ctx


def _paper_qa_block(ctx: dict) -> str:
    """论文信息块：作为多轮对话的首条 user 消息，每轮重建（入库后自动含全文）。"""
    b = (f"TITLE: {ctx['title']}\nAUTHORS: {ctx['authors']}\n"
         f"ABSTRACT: {ctx['abstract'][:1200]}")
    if ctx["segments"]:
        b += "\nFULL_TEXT_SEGMENTS（该论文已入库，以下为按问题检索到的正文片段）:\n" + "\n".join(ctx["segments"])
    else:
        b += "\n（该论文尚未入库，目前只有标题与摘要，正文细节请如实说明未知）"
    return "论文信息：\n" + b


def paper_qa_session(rec_id: str) -> dict:
    """取某推荐对应的问答会话（含历史消息）；无会话时返回空。"""
    row = db.one("SELECT id, title, created_at FROM paper_qa_sessions WHERE rec_id=?", (rec_id,))
    if not row:
        return {"session_id": "", "messages": []}
    msgs = db.q("SELECT role, content, ts FROM paper_qa_messages WHERE session_id=? ORDER BY rowid", (row["id"],))
    return {"session_id": row["id"], "title": row["title"], "created_at": row["created_at"], "messages": msgs}


def ask_paper(rec_id: str, question: str, session_id: str = "") -> dict:
    """雷达论文多轮追问：每条推荐一个持久会话，消息落库。

    每轮上下文 = 论文信息块（标题+摘要，入库后自动追加全文片段）+ 最近历史 + 当前问题；
    单次 LLM 调用，不做工具循环。
    """
    question = (question or "").strip()
    if not question:
        raise ValueError("question required")
    ctx = _paper_context(rec_id, question)  # 顺带校验 rec 存在

    sess = None
    if session_id:
        sess = db.one("SELECT * FROM paper_qa_sessions WHERE id=? AND rec_id=?", (session_id, rec_id))
        if not sess:
            raise ValueError("session not found")
    else:
        sess = db.one("SELECT * FROM paper_qa_sessions WHERE rec_id=? ORDER BY rowid DESC LIMIT 1", (rec_id,))
    if sess is None:
        sess = {"id": util.new_id("pqa_"), "rec_id": rec_id}
        db.x("INSERT INTO paper_qa_sessions(id, rec_id, title, created_at, updated_at) VALUES (?,?,?,?,?)",
             (sess["id"], rec_id, ctx["title"][:60], util.utcnow(), util.utcnow()))

    hist = db.q("SELECT role, content FROM paper_qa_messages WHERE session_id=? ORDER BY rowid",
                (sess["id"],))[-_PAPER_QA_HISTORY_MAX:]
    messages = [
        {"role": "system", "content": PAPER_QA_SYS},
        {"role": "user", "content": _paper_qa_block(ctx)},
    ]
    messages.extend({"role": m["role"], "content": m["content"]} for m in hist)
    messages.append({"role": "user", "content": question})

    ans = (llm.get_strong().chat(messages, temperature=0.3).content or "").strip() or "（无回答）"

    now = util.utcnow()
    db.x("INSERT INTO paper_qa_messages(id, session_id, role, content, ts) VALUES (?,?,?,?,?)",
         (util.new_id("pqa_m_"), sess["id"], "user", question, now))
    db.x("INSERT INTO paper_qa_messages(id, session_id, role, content, ts) VALUES (?,?,?,?,?)",
         (util.new_id("pqa_m_"), sess["id"], "assistant", ans, now))
    db.x("UPDATE paper_qa_sessions SET updated_at=? WHERE id=?", (now, sess["id"]))
    db.record_event("user", "digest-paper-ask", rec_id, {"session_id": sess["id"], "question": question[:120]})
    return {"session_id": sess["id"], "answer": ans}
