"""QA agent：检索式工具循环 + 硬引用校验。

工具：search / read_segments / search_notes / read_note_sections / list_sources / answer(终止)。
引用校验是硬步骤：answer 的每条 citation 必须能在库内（且范围允许）重新读到原文片段，
quote 须为该片段文本的子串，否则丢弃。
"""

from __future__ import annotations

import json
import logging
import re
import threading

from app.agents.prompts import GLOBAL_QA_SYS, QA_AGENT_SYS
from app.agents.runtime import run
from app.core import db, llm
from app.qa import retrieval

log = logging.getLogger("kb.qa")

ANCHOR_RE = re.compile(r"\[\[@src:([A-Za-z0-9_\-]+)#(\d+)\]\]")

# 行为纠偏 nudge：检索器对离题查询总会返回弱相关片段（不会 0 命中），
# 靠"只搜索、不读、不答"的循环特征 + 连续空检索触发，把离题问题推向明确拒答。
REFUSAL_NUDGE = ("（系统提示：你已多轮检索仍无充分依据。若现有片段不足以回答问题，"
                 "请立即调用 answer 工具明确拒答（如「库内未找到相关依据」），不要继续检索。）")


def _qa_nudge_state() -> dict:
    return {"empty_streak": 0, "search_only_streak": 0}


def _make_on_turn(state: dict):
    def on_turn(turn: int, calls: list[tuple[str, str]]):
        names = [n for n, _ in calls]
        searches = [r for n, r in calls if n in {"search", "search_notes"}]
        if names and all(n in {"search", "search_notes"} for n in names):
            state["search_only_streak"] += 1
            if all(r.strip() == "[]" for r in searches):
                state["empty_streak"] += max(len(searches), 1)
            else:
                state["empty_streak"] = 0
        else:
            # 读了片段 / 列了来源 = 在消化证据，重置循环计数
            state["search_only_streak"] = 0
            state["empty_streak"] = 0
        if state["empty_streak"] >= 2 or state["search_only_streak"] >= 3:
            return REFUSAL_NUDGE
        return None

    return on_turn

TOOLS = [
    {"type": "function", "function": {
        "name": "search", "description": "在库内检索片段。可多次调用、可自行改写/拆解查询。",
        "parameters": {"type": "object", "properties": {
            "query": {"type": "string", "description": "检索查询（中/英）"},
            "k": {"type": "integer", "description": "返回条数，默认6"}}, "required": ["query"]}}},
    {"type": "function", "function": {
        "name": "read_segments", "description": "按 segment_id 读取片段全文，用于核实现细节。",
        "parameters": {"type": "object", "properties": {
            "segment_ids": {"type": "array", "items": {"type": "string"}}}, "required": ["segment_ids"]}}},
    {"type": "function", "function": {
        "name": "search_notes", "description": "检索库内笔记正文与用户批注；返回 note_id、section_id 和正文。",
        "parameters": {"type": "object", "properties": {
            "query": {"type": "string"}, "k": {"type": "integer"}}, "required": ["query"]}}},
    {"type": "function", "function": {
        "name": "read_note_sections", "description": "按 section_id 读取笔记小节全文，用于核实笔记引用。",
        "parameters": {"type": "object", "properties": {
            "section_ids": {"type": "array", "items": {"type": "string"}}}, "required": ["section_ids"]}}},
    {"type": "function", "function": {
        "name": "list_sources", "description": "列出当前范围内的来源（id 与标题）。",
        "parameters": {"type": "object", "properties": {}}}},
    {"type": "function", "function": {
        "name": "answer", "description": "给出最终回答与引用。citations 必须是检索真实返回的片段。",
        "parameters": {"type": "object", "properties": {
            "answer": {"type": "string"},
            "citations": {"type": "array", "items": {"type": "object", "properties": {
                "segment_id": {"type": "string"}, "source_id": {"type": "string"},
                "note_id": {"type": "string"}, "section_id": {"type": "string"},
                "quote": {"type": "string"}}}}},
            "required": ["answer"]}}},
]


def _norm(s: str) -> str:
    return re.sub(r"\s+", "", (s or ""))


def verify_citations(citations: list[dict], allow: list[str] | None, note_allow: list[str] | None = None,
                     evidence_segments: set[str] | None = None, evidence_notes: set[str] | None = None) -> list[dict]:
    ok = []
    for c in citations or []:
        sid, src = c.get("segment_id"), c.get("source_id")
        quote = c.get("quote") or ""
        if sid:
            if evidence_segments is not None and sid not in evidence_segments:
                continue
            row = db.one("SELECT text, source_id FROM segments WHERE id=?", (sid,))
            if not row or (quote and _norm(quote) not in _norm(row["text"])):
                continue
            if (allow is not None and row["source_id"] not in allow) or (src and src != row["source_id"]):
                continue
            ok.append({"segment_id": sid, "source_id": row["source_id"],
                       "quote": (quote or row["text"][:160]).strip(), "verified": True})
            continue
        nid, section_id = c.get("note_id"), c.get("section_id")
        if evidence_notes is not None and section_id not in evidence_notes:
            continue
        if not nid or not section_id or (note_allow is not None and nid not in note_allow):
            continue
        row = db.one("SELECT note_id, body_md FROM note_sections WHERE id=? AND note_id=?", (section_id, nid))
        if not row or (quote and _norm(quote) not in _norm(row["body_md"])):
            continue
        ok.append({"note_id": nid, "section_id": section_id,
                   "quote": (quote or row["body_md"][:160]).strip(), "verified": True})
    return ok


def _execute(name: str, args: dict, ctx: dict) -> tuple[str, dict | None]:
    scope = ctx.get("scope") or {}
    if name == "search":
        hits = retrieval.search(args.get("query", ""), k=int(args.get("k", 6)), scope=scope)
        ctx.setdefault("evidence_segments", set()).update(h["segment_id"] for h in hits)
        slim = [{"segment_id": h["segment_id"], "source_id": h["source_id"], "seq": h["seq"],
                 "heading_path": h["heading_path"], "text": h["text"][:500]} for h in hits]
        return json.dumps(slim, ensure_ascii=False), None
    if name == "read_segments":
        rows = retrieval.read_segments(args.get("segment_ids", []), scope=scope)
        ctx.setdefault("evidence_segments", set()).update(r["id"] for r in rows)
        slim = [{"segment_id": r["id"], "source_id": r["source_id"], "seq": r["seq"], "text": r["text"][:1200]} for r in rows]
        return json.dumps(slim, ensure_ascii=False), None
    if name == "search_notes":
        hits = retrieval.search_notes(args.get("query", ""), k=int(args.get("k", 6)), scope=scope)
        ctx.setdefault("evidence_notes", set()).update(h["section_id"] for h in hits)
        slim = [{"note_id": h["note_id"], "section_id": h["section_id"], "seq": h["seq"],
                 "heading": h["heading"], "title": h["title"], "text": h["text"][:1200]} for h in hits]
        return json.dumps(slim, ensure_ascii=False), None
    if name == "read_note_sections":
        rows = retrieval.read_note_sections(args.get("section_ids", []), scope=scope)
        ctx.setdefault("evidence_notes", set()).update(r["id"] for r in rows)
        slim = [{"note_id": r["note_id"], "section_id": r["id"], "seq": r["seq"],
                 "heading": r["heading"], "title": r["title"], "text": r["text"][:2000]} for r in rows]
        return json.dumps(slim, ensure_ascii=False), None
    if name == "list_sources":
        allow = retrieval.scope_source_ids(scope)
        if allow == []:
            return "[]", None
        rows = db.q("SELECT id, title FROM sources" + (" WHERE id IN (%s)" % ",".join("?" * len(allow)) if allow else ""),
                    tuple(allow) if allow else ())
        return json.dumps(rows, ensure_ascii=False), None
    if name == "answer":
        verified = verify_citations(
            args.get("citations", []), retrieval.scope_source_ids(scope), retrieval.scope_note_ids(scope),
            ctx.get("evidence_segments"), ctx.get("evidence_notes"),
        )
        return json.dumps({"ok": True}), {"answer": args.get("answer", ""), "citations": verified}
    return json.dumps({"error": f"unknown tool {name}"}), None


def ask(question: str, scope: dict | None = None, max_turns: int = 8, on_event=None,
        cancel: threading.Event | None = None) -> dict:
    allow = retrieval.scope_source_ids(scope)
    if allow == []:
        n_sources = 0
    else:
        cond = (" WHERE id IN (%s)" % ",".join("?" * len(allow))) if allow else ""
        cnt_row = db.one(f"SELECT COUNT(*) c FROM sources{cond}", tuple(allow) if allow else ())
        n_sources = cnt_row["c"] if cnt_row else 0
    note_scope = retrieval.scope_note_ids(scope)
    n_notes = len(note_scope) if note_scope is not None else len(db.q("SELECT id FROM notes"))
    user = f"QUESTION: {question}\n（范围内来源数：{n_sources}，笔记数：{n_notes}。请先 search 或 search_notes 再 answer。）"
    return run(QA_AGENT_SYS, user, TOOLS, _execute, max_turns=max_turns, on_event=on_event,
               ctx={"scope": scope or {}}, cancel=cancel, on_turn=_make_on_turn(_qa_nudge_state()))


def global_ask(question: str, on_event=None, max_turns: int = 16,
               cancel: threading.Event | None = None) -> dict:
    """全局型问答（库级综合）：分类树 map（每类取相关片段）→ reduce（GLOBAL_QA 综合 + 引用硬校验）。"""
    steps: list[dict] = []

    def emit(ev: dict) -> None:
        if on_event:
            on_event(ev)

    pool: dict[str, dict] = {}
    cats = db.q("SELECT id, name FROM categories ORDER BY name LIMIT 10")
    for c in cats:
        if cancel is not None and cancel.is_set():
            break
        scope = {"category_id": c["id"]}
        allow = retrieval.scope_source_ids(scope)
        if not allow:
            continue
        try:
            hits = retrieval.search(f"{c['name']} {question}", k=4, scope=scope)
        except Exception as e:
            log.debug("global ask map: category search failed (%s): %s", c["name"], e)
            hits = []
        for h in hits:
            h2 = dict(h)
            h2["category"] = c["name"]
            pool[h["segment_id"]] = h2
        steps.append({"name": "map:category", "args": {"category": c["name"], "hits": len(hits)}})
        emit({"type": "tool_call", "turn": 0, "name": "map:category", "args": {"category": c["name"]}})
        emit({"type": "tool_result", "name": "map:category"})
    if cancel is not None and cancel.is_set():
        # 已取消（客户端断开等）：不再做全库兜底与 reduce，保留已完成的 map 步骤
        steps.append({"name": "cancelled", "args": {}})
        return {"answer": "", "citations": [], "steps": steps, "truncated": True, "cancelled": True}
    if not pool:
        # 无分类树（或分类下无内容）→ 全库检索兜底
        try:
            for h in retrieval.search(question, k=12, scope=None):
                pool[h["segment_id"]] = h
        except Exception as e:
            log.warning("global ask map: full-library fallback search failed: %s", e)
        steps.append({"name": "map:all", "args": {"hits": len(pool)}})
        emit({"type": "tool_call", "turn": 0, "name": "map:all", "args": {}})
        emit({"type": "tool_result", "name": "map:all"})

    presented = list(pool.values())[:30]
    body = "\n".join(
        f"[{s.get('category', '全库')}] {s['source_id']}#{s.get('seq', '?')} {s['text'][:300]}"
        for s in presented
    )
    user = f"QUESTION: {question}\nSEGMENTS_BY_CATEGORY:\n{body or '（库内无相关内容）'}"
    res = llm.get_strong().chat(
        [{"role": "system", "content": GLOBAL_QA_SYS}, {"role": "user", "content": user}], temperature=0.2
    )
    answer = (res.content or "").strip() or "（库内未找到充分依据）"
    emit({"type": "answer", "content": answer})

    cits = []
    pool_ids = {s["segment_id"] for s in presented}
    for sid, seq in set(ANCHOR_RE.findall(answer)):
        row = db.one("SELECT id, text FROM segments WHERE source_id=? AND seq=?", (sid, int(seq)))
        if row and row["id"] in pool_ids:
            cits.append({"segment_id": row["id"], "source_id": sid, "quote": row["text"][:120], "verified": True})
    steps.append({"name": "reduce", "args": {"segments": len(pool), "citations": len(cits)}})
    return {"answer": answer, "citations": cits, "steps": steps, "truncated": False}
