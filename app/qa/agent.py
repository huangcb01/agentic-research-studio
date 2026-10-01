"""QA agent：检索式工具循环 + 硬引用校验。

工具：search / read_segments / list_sources / answer(终止)。
引用校验是硬步骤：answer 的每条 citation 必须能在库内（且范围允许）重新读到原文片段，
quote 须为该片段文本的子串，否则丢弃。
"""

from __future__ import annotations

import json
import re

from app.agents.prompts import QA_AGENT_SYS
from app.agents.runtime import run
from app.core import db
from app.qa import retrieval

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
        "name": "list_sources", "description": "列出当前范围内的来源（id 与标题）。",
        "parameters": {"type": "object", "properties": {}}}},
    {"type": "function", "function": {
        "name": "answer", "description": "给出最终回答与引用。citations 必须是检索真实返回的片段。",
        "parameters": {"type": "object", "properties": {
            "answer": {"type": "string"},
            "citations": {"type": "array", "items": {"type": "object", "properties": {
                "segment_id": {"type": "string"}, "source_id": {"type": "string"}, "quote": {"type": "string"}}}}},
            "required": ["answer"]}}},
]


def _norm(s: str) -> str:
    return re.sub(r"\s+", "", (s or ""))


def verify_citations(citations: list[dict], allow: list[str] | None) -> list[dict]:
    ok = []
    for c in citations or []:
        sid, src = c.get("segment_id"), c.get("source_id")
        if not sid:
            continue
        if allow and src not in allow:
            continue
        row = db.one("SELECT text, source_id FROM segments WHERE id=?", (sid,))
        if not row:
            continue
        quote = c.get("quote") or ""
        if quote and _norm(quote) not in _norm(row["text"]):
            # 硬校验：引用文本无法在片段中找到 → 丢弃（防止编造）
            continue
        ok.append({"segment_id": sid, "source_id": row["source_id"],
                   "quote": (c.get("quote") or row["text"][:160]).strip(), "verified": True})
    return ok


def _execute(name: str, args: dict, ctx: dict) -> tuple[str, dict | None]:
    scope = ctx.get("scope") or {}
    if name == "search":
        hits = retrieval.search(args.get("query", ""), k=int(args.get("k", 6)), scope=scope)
        slim = [{"segment_id": h["segment_id"], "source_id": h["source_id"], "seq": h["seq"],
                 "heading_path": h["heading_path"], "text": h["text"][:500]} for h in hits]
        return json.dumps(slim, ensure_ascii=False), None
    if name == "read_segments":
        rows = retrieval.read_segments(args.get("segment_ids", []))
        slim = [{"segment_id": r["id"], "source_id": r["source_id"], "seq": r["seq"], "text": r["text"][:1200]} for r in rows]
        return json.dumps(slim, ensure_ascii=False), None
    if name == "list_sources":
        allow = retrieval.scope_source_ids(scope)
        rows = db.q("SELECT id, title FROM sources" + (" WHERE id IN (%s)" % ",".join("?" * len(allow)) if allow else ""),
                    tuple(allow) if allow else ())
        return json.dumps(rows, ensure_ascii=False), None
    if name == "answer":
        verified = verify_citations(args.get("citations", []), retrieval.scope_source_ids(scope))
        return json.dumps({"ok": True}), {"answer": args.get("answer", ""), "citations": verified}
    return json.dumps({"error": f"unknown tool {name}"}), None


def ask(question: str, scope: dict | None = None, max_turns: int = 8, on_event=None) -> dict:
    allow = retrieval.scope_source_ids(scope)
    cond = (" WHERE id IN (%s)" % ",".join("?" * len(allow))) if allow else ""
    n_sources = db.one(f"SELECT COUNT(*) c FROM sources{cond}", tuple(allow) if allow else ())["c"]
    user = f"QUESTION: {question}\n（范围内来源数：{n_sources}。请先 search 再 answer。）"
    return run(QA_AGENT_SYS, user, TOOLS, _execute, max_turns=max_turns, on_event=on_event,
               ctx={"scope": scope or {}})


def global_ask(question: str, on_event=None, max_turns: int = 16) -> dict:
    """全局问答（P2）：全库检索，map-reduce 由多轮 search 近似实现。"""
    return ask(question, scope={}, max_turns=max_turns, on_event=on_event)
