"""MCP Server（stdio，JSON-RPC 2.0）：让外部 agent（OpenCode / Claude 等）只读查询知识库。

运行：uv run python -m app.mcp
配置示例（opencode.json / claude_desktop_config.json）：
  {"mcpServers": {"kb": {"command": "uv", "args": ["run", "python", "-m", "app.mcp"], "cwd": "<repo>"}}}

只读工具：kb_search / kb_list_sources / kb_read_note / kb_read_segment /
          kb_get_bibtex / kb_list_categories / kb_latest_digest
（写操作二期再开放。）
"""

from __future__ import annotations

import json
import sys


def _text(payload) -> dict:
    s = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False, indent=1)
    return {"content": [{"type": "text", "text": s}]}


def _tool_search(args: dict):
    from app.qa import retrieval

    hits = retrieval.search(args.get("query", ""), k=int(args.get("k", 8)), scope=None)
    return _text([{"segment_id": h["segment_id"], "source_id": h["source_id"], "seq": h["seq"],
                   "heading_path": h["heading_path"], "text": h["text"]} for h in hits])


def _tool_list_sources(args: dict):
    from app.core import db

    q = (args.get("q") or "").strip()
    rows = db.q(
        "SELECT id, title, authors, type, status, external_id, created_at FROM sources "
        + ("WHERE title LIKE ? OR authors LIKE ? " if q else "")
        + "ORDER BY created_at DESC LIMIT 100",
        (f"%{q}%", f"%{q}%") if q else (),
    )
    return _text(rows)


def _tool_read_note(args: dict):
    from app.core import db
    from app.notes import service

    # 先查 DB 校验 note_id，防止伪造的相对路径（如 ../../x）触发路径穿越
    note_id = args.get("note_id", "")
    if not db.one("SELECT id FROM notes WHERE id=?", (note_id,)):
        return _text({"error": "note not found"})
    return _text(service.read_note(note_id) or {"error": "note file missing"})


def _tool_read_segment(args: dict):
    from app.core import db

    row = db.one("SELECT * FROM segments WHERE id=?", (args.get("segment_id", ""),))
    return _text(row if row else {"error": "segment not found"})


def _tool_get_bibtex(args: dict):
    from app.notes import bibtex

    return _text(bibtex.resolve(args.get("source_id", ""), refresh=False))


def _tool_list_categories(args: dict):
    from app.api.categories import get_tree

    return _text(get_tree())


def _tool_latest_digest(args: dict):
    from app.discovery import digest

    return _text(digest.latest(limit=int(args.get("limit", 10))))


_HANDLERS = {
    "kb_search": _tool_search,
    "kb_list_sources": _tool_list_sources,
    "kb_read_note": _tool_read_note,
    "kb_read_segment": _tool_read_segment,
    "kb_get_bibtex": _tool_get_bibtex,
    "kb_list_categories": _tool_list_categories,
    "kb_latest_digest": _tool_latest_digest,
}

_TOOLS = [
    {"name": "kb_search", "description": "在本地知识库中混合检索片段（向量+全文），返回带定位的原文片段。",
     "inputSchema": {"type": "object", "properties": {"query": {"type": "string"}, "k": {"type": "integer", "default": 8}},
                    "required": ["query"]}},
    {"name": "kb_list_sources", "description": "列出知识库中的来源（论文/文档），可按关键词过滤。",
     "inputSchema": {"type": "object", "properties": {"q": {"type": "string"}}}},
    {"name": "kb_read_note", "description": "读取一条知识笔记的完整 Markdown（含用户手写区）。",
     "inputSchema": {"type": "object", "properties": {"note_id": {"type": "string"}}, "required": ["note_id"]}},
    {"name": "kb_read_segment", "description": "按 segment_id 读取片段全文。",
     "inputSchema": {"type": "object", "properties": {"segment_id": {"type": "string"}}, "required": ["segment_id"]}},
    {"name": "kb_get_bibtex", "description": "取某来源的标准化 BibTeX。",
     "inputSchema": {"type": "object", "properties": {"source_id": {"type": "string"}}, "required": ["source_id"]}},
    {"name": "kb_list_categories", "description": "列出分类树及每个分类下的条目。",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "kb_latest_digest", "description": "取最近一次每日雷达推荐。",
     "inputSchema": {"type": "object", "properties": {"limit": {"type": "integer", "default": 10}}}},
]


def _handle(method: str, params: dict | None, msg_id) -> dict | None:
    if method == "initialize":
        return {"jsonrpc": "2.0", "id": msg_id, "result": {
            "protocolVersion": "2024-11-05",
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "agentic-kb", "version": "0.1.0"},
        }}
    if method in ("notifications/initialized", "initialized", "notifications/cancelled"):
        return None
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": msg_id, "result": {"tools": _TOOLS}}
    if method == "tools/call":
        name = (params or {}).get("name", "")
        args = (params or {}).get("arguments", {}) or {}
        fn = _HANDLERS.get(name)
        if not fn:
            return {"jsonrpc": "2.0", "id": msg_id,
                    "result": {"content": [{"type": "text", "text": f"unknown tool: {name}"}], "isError": True}}
        try:
            return {"jsonrpc": "2.0", "id": msg_id, "result": fn(args)}
        except Exception as e:
            return {"jsonrpc": "2.0", "id": msg_id,
                    "result": {"content": [{"type": "text", "text": f"error: {e}"}], "isError": True}}
    if method == "ping":
        return {"jsonrpc": "2.0", "id": msg_id, "result": {}}
    if msg_id is None:
        return None
    return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": -32601, "message": f"method not found: {method}"}}


def main() -> None:
    from app.core import db

    db.init_db()
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            continue
        resp = _handle(msg.get("method", ""), msg.get("params"), msg.get("id"))
        if resp is not None:
            sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
