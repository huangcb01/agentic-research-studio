"""MCP Server（stdio，JSON-RPC 2.0）：让外部 agent（OpenCode / Claude 等）查询与管理知识库。

运行：uv run python -m app.mcp
配置示例（opencode.json / claude_desktop_config.json）：
  {"mcpServers": {"kb": {"command": "uv", "args": ["run", "python", "-m", "app.mcp"], "cwd": "<repo>"}}}

工具分三组：
- 只读（恒开放）：kb_search / kb_list_sources / kb_read_note / kb_read_segment /
                  kb_get_bibtex / kb_list_categories / kb_latest_digest / kb_paper_ask
- 写 / 任务（门控）：需要 .env 设 KB_MCP_WRITABLE=1；KB_MCP_TOKEN 仅在外部
  agent 需要进程间保护时可选配置。个人本机 Paseo 使用不需要登录或 token。

写操作全部走与 Paseo/API 相同的 service/pipeline 通道（persist_note 等），因此
auto/用户区分离、版本历史、git 自动提交、向量重算对用户不可见地保持一致。
任务类工具拉起 detached worker 子进程（app/workers/），状态落 jobs 表，kb_job_status 查询。
"""

from __future__ import annotations

import contextlib
import json
import os
import sys


def _text(payload) -> dict:
    s = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False, indent=1)
    return {"content": [{"type": "text", "text": s}]}


def _writable() -> bool:
    """写/任务工具门控：个人本机模式只需显式开启。

    KB_MCP_TOKEN 仍可作为外部 agent 的可选进程间门控；未配置 token 时，
    Paseo 本地工作区可直接使用写工具，不出现用户登录流程。
    """
    from app.config import settings

    if not settings.mcp_writable:
        return False
    if not settings.mcp_token:
        return True
    return os.environ.get("KB_MCP_TOKEN", "") == settings.mcp_token


# ---------------- 只读工具 ----------------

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


def _tool_paper_ask(args: dict):
    from app.discovery import digest

    rec_id = (args.get("rec_id") or "").strip()
    question = (args.get("question") or "").strip()
    if not rec_id or not question:
        return _text({"error": "rec_id and question required"})
    try:
        return _text(digest.ask_paper(rec_id, question, (args.get("session_id") or "").strip()))
    except ValueError as e:
        return _text({"error": str(e)})


# ---------------- 写工具 ----------------

def _note_path_info(note_id: str) -> dict[str, str]:
    from pathlib import Path

    from app.notes import service

    data_rel = service.note_rel(note_id)
    abs_path = service.note_path(note_id).resolve()
    repo_root = Path(__file__).resolve().parents[1]
    try:
        rel_path = abs_path.relative_to(repo_root).as_posix()
    except ValueError:
        rel_path = abs_path.as_posix()
    return {
        "path": data_rel,
        "rel_path": rel_path,
        "abs_path": abs_path.as_posix(),
    }


def _tool_create_note(args: dict):
    from app.core import db, util
    from app.notes import sections, service

    title = (args.get("title") or "").strip()
    if not title:
        return _text({"error": "title required"})
    note_type = (args.get("note_type") or "note").strip()
    if note_type not in {"note", "report", "research"}:
        return _text({"error": "note_type 必须是 note、report 或 research"})
    sids = [s for s in (args.get("source_ids") or []) if db.one("SELECT id FROM sources WHERE id=?", (s,))]
    if args.get("source_ids") and not sids:
        return _text({"error": "no valid source_ids"})
    note_id = service.create_note(title, sids, note_type=note_type)
    content = (args.get("content") or "").strip()
    if content:
        # 自由内容笔记（手写形态：frontmatter + 正文，无 auto 区）
        meta = sections.new_note_meta(title, sids, util.utcnow())
        meta["type"] = note_type
        md = sections.dump_frontmatter(meta) + "\n" + content + "\n"
    else:
        md = sections.build_note_md(title, sids, util.utcnow(), auto={k: "" for k, _ in sections.CANONICAL_AUTO})
        md = sections.set_frontmatter(md, type=note_type)
    service.persist_note(note_id, md, "agent")
    db.record_event(
        "agent:mcp",
        "note-created",
        note_id,
        {"title": title, "source_ids": sids, "has_content": bool(content), "note_type": note_type},
    )
    return _text({"note_id": note_id, "title": title, "note_type": note_type, **_note_path_info(note_id)})


def _tool_write_note(args: dict):
    from app.core import db
    from app.notes import sections, service

    note_id = args.get("note_id", "")
    row = db.one("SELECT id, type FROM notes WHERE id=?", (note_id,))
    if not row:
        return _text({"error": "note not found"})
    md = args.get("markdown") or ""
    if not md.strip():
        return _text({"error": "markdown required"})
    meta, _ = sections.parse_frontmatter(md)
    if not meta.get("title"):
        return _text({"error": "markdown 必须包含 frontmatter（title 等），可先用 kb_read_note 取当前全文后修改"})
    service.persist_note(note_id, md, "agent")
    note_type = str(meta.get("type") or row.get("type") or "note")
    db.record_event("agent:mcp", "note-written", note_id, {"title": meta.get("title", ""), "note_type": note_type})
    return _text({"note_id": note_id, "title": meta.get("title", ""), "note_type": note_type, **_note_path_info(note_id)})


def _tool_update_section(args: dict):
    from app.core import db
    from app.notes import sections, service

    note_id = args.get("note_id", "")
    key = args.get("key", "")
    content = args.get("content") or ""
    if not db.one("SELECT id FROM notes WHERE id=?", (note_id,)):
        return _text({"error": "note not found"})
    if key not in {k for k, _ in sections.CANONICAL_AUTO}:
        return _text({"error": f"未知 auto 区: {key}；可选: " + ", ".join(k for k, _ in sections.CANONICAL_AUTO)})
    md = service.read_note(note_id)
    if not md.strip():
        return _text({"error": "note file missing"})
    service.persist_note(note_id, sections.replace_auto(md, key, content.strip()), "agent")
    db.record_event("agent:mcp", "note-section-updated", note_id, {"key": key})
    return _text({"note_id": note_id, "key": key, **_note_path_info(note_id)})


def _tool_set_category(args: dict):
    from app.classify import tree
    from app.core import db

    item_kind = args.get("item_kind", "")
    item_id = args.get("item_id", "")
    to_cat = args.get("category_id", "")
    if item_kind not in {"source", "note"}:
        return _text({"error": "item_kind 必须是 source 或 note"})
    exists = db.one("SELECT id FROM notes WHERE id=?", (item_id,)) if item_kind == "note" else db.one("SELECT id FROM sources WHERE id=?", (item_id,))
    if not exists:
        return _text({"error": f"{item_kind} not found"})
    if to_cat and not db.one("SELECT id FROM categories WHERE id=?", (to_cat,)):
        return _text({"error": "category not found"})
    if not to_cat:
        # 清空归属（Web 无此操作，MCP 侧补齐）：直接删关联行，不走 move_item（其 to_cat 必填非空）
        db.x("DELETE FROM category_items WHERE item_kind=? AND item_id=?", (item_kind, item_id))
        if item_kind == "note":
            db.x("UPDATE notes SET category_id='' WHERE id=?", (item_id,))
        db.record_event("agent:mcp", "category-cleared", item_id, {"item_kind": item_kind})
        return _text({"item_kind": item_kind, "item_id": item_id, "category_id": ""})
    if item_kind == "note":
        from_cats = [exists["category_id"]] if exists.get("category_id") else [""]
    else:
        from_cats = [r["category_id"] for r in db.q("SELECT category_id FROM category_items WHERE item_kind=? AND item_id=?", (item_kind, item_id))] or [""]
    for fc in from_cats:
        tree.move_item(item_kind, item_id, fc, to_cat)
    db.record_event("agent:mcp", "category-moved", item_id, {"item_kind": item_kind, "to": to_cat})
    return _text({"item_kind": item_kind, "item_id": item_id, "category_id": to_cat})


def _tool_create_category(args: dict):
    from app.classify import tree
    from app.core import db

    name = (args.get("name") or "").strip()
    if not name:
        return _text({"error": "name required"})
    parent_id = args.get("parent_id", "")
    if parent_id and not db.one("SELECT id FROM categories WHERE id=?", (parent_id,)):
        return _text({"error": "parent category not found"})
    cid = tree.create_category(name, parent_id, args.get("description", ""))
    db.record_event("agent:mcp", "category-created", cid, {"name": name, "parent_id": parent_id})
    return _text({"category_id": cid, "name": name})


def _tool_merge_category(args: dict):
    from app.core import db

    src = args.get("from_category_id", "")
    dst = args.get("into_category_id", "")
    if not db.one("SELECT id FROM categories WHERE id=?", (src,)) or not db.one("SELECT id FROM categories WHERE id=?", (dst,)):
        return _text({"error": "category not found"})
    if src == dst:
        return _text({"error": "same category"})
    from app.api.categories import _collect_subtree

    if dst in _collect_subtree(src):
        return _text({"error": "不能合并到自身或其子孙"})
    db.x("UPDATE categories SET parent_id=? WHERE parent_id=?", (dst, src))
    db.x("UPDATE category_items SET category_id=? WHERE category_id=?", (dst, src))
    db.x("UPDATE notes SET category_id=? WHERE category_id=?", (dst, src))
    db.x("DELETE FROM categories WHERE id=?", (src,))
    db.record_event("agent:mcp", "category-merged", dst, {"from": src})
    return _text({"merged_into": dst, "from": src})


def _tool_delete_note(args: dict):
    from app.core import db
    from app.notes import service

    note_id = args.get("note_id", "")
    if not db.one("SELECT id FROM notes WHERE id=?", (note_id,)):
        return _text({"error": "note not found"})
    service.delete_note(note_id, actor="agent")
    return _text({"deleted": note_id, "recoverable_via": "notes/ 内嵌 git 历史"})


def _tool_delete_source(args: dict):
    from app.core import db
    from app.ingest import pipeline

    source_id = args.get("source_id", "")
    if not db.one("SELECT id FROM sources WHERE id=?", (source_id,)):
        return _text({"error": "source not found"})
    pipeline.delete_source(source_id, actor="agent")
    return _text({"deleted": source_id})


def _tool_merge_source(args: dict):
    from app.core import db
    from app.ingest import pipeline

    keep = args.get("keep_source_id", "")
    merge_from = args.get("duplicate_source_id", "")
    if not db.one("SELECT id FROM sources WHERE id=?", (keep,)) or not db.one("SELECT id FROM sources WHERE id=?", (merge_from,)):
        return _text({"error": "source not found"})
    out = pipeline.merge_sources(keep, merge_from, actor="agent")
    return _text(out)


def _tool_edit_segment(args: dict):
    from app.core import db
    from app.ingest import pipeline

    source_id = args.get("source_id", "")
    try:
        seq = int(args.get("seq", -1))
    except (TypeError, ValueError):
        return _text({"error": "seq required (int)"})
    if not db.one("SELECT id FROM sources WHERE id=?", (source_id,)):
        return _text({"error": "source not found"})
    try:
        segment_id = pipeline.edit_segment_text(source_id, seq, args.get("text", ""), actor="agent")
    except ValueError as e:
        return _text({"error": str(e)})
    return _text({"segment_id": segment_id})


def _tool_compile_wiki(args: dict):
    from app.core import db
    from app.workers import base

    category_id = args.get("category_id", "")
    if not db.one("SELECT id FROM categories WHERE id=?", (category_id,)):
        return _text({"error": "category not found"})
    job_id = base.launch("compile", "--category-id", category_id, agent="mcp")
    return _text({"job_id": job_id, "status": "queued", "query": "kb_job_status"})


# ---------------- 任务工具 ----------------

def _tool_ingest_file(args: dict):
    from app.workers import base

    path = (args.get("path") or "").strip()
    url = (args.get("url") or "").strip()
    arxiv_id = (args.get("arxiv_id") or "").strip()
    if sum([bool(path), bool(url), bool(arxiv_id)]) != 1:
        return _text({"error": "必须且只能提供 path、url、arxiv_id 之一"})
    extra: list[str] = []
    if path:
        extra += ["--path", path]
    elif url:
        extra += ["--url", url]
    else:
        extra += ["--arxiv-id", arxiv_id]
    if args.get("source_type"):
        extra += ["--type", args["source_type"]]
    if args.get("external_id"):
        extra += ["--external-id", args["external_id"]]
    job_id = base.launch("ingest", *extra, agent="mcp")
    return _text({"job_id": job_id, "status": "queued", "query": "kb_job_status（完成后 result 含 source_id/note_id，重复内容时含 duplicate_of）"})


def _tool_run_radar(args: dict):
    from app.workers import base

    job_id = base.launch("radar", agent="mcp")
    return _text({"job_id": job_id, "status": "queued", "query": "kb_job_status"})


def _tool_run_lint(args: dict):
    from app.workers import base

    job_id = base.launch("lint", agent="mcp")
    return _text({"job_id": job_id, "status": "queued", "query": "kb_job_status"})


def _tool_run_weekly(args: dict):
    from app.workers import base

    job_id = base.launch("weekly", agent="mcp")
    return _text({"job_id": job_id, "status": "queued", "query": "kb_job_status"})


def _tool_run_version_check(args: dict):
    from app.workers import base

    job_id = base.launch("version-check", agent="mcp")
    return _text({"job_id": job_id, "status": "queued", "query": "kb_job_status"})


def _tool_job_status(args: dict):
    from app.core import db

    job_id = args.get("job_id", "")
    row = db.one("SELECT * FROM jobs WHERE id=?", (job_id,))
    if not row:
        return _text({"error": "job not found"})
    result = None
    log_text = row.get("log") or ""
    for line in reversed(log_text.splitlines()):
        if line.startswith("RESULT: "):
            with contextlib.suppress(json.JSONDecodeError):
                result = json.loads(line[len("RESULT: "):])
            break
    return _text({**{k: row[k] for k in row if k != "log"}, "result": result, "log_tail": log_text[-1500:]})


_WRITE_HANDLERS = {
    "kb_create_note": _tool_create_note,
    "kb_write_note": _tool_write_note,
    "kb_update_section": _tool_update_section,
    "kb_set_category": _tool_set_category,
    "kb_create_category": _tool_create_category,
    "kb_merge_category": _tool_merge_category,
    "kb_delete_note": _tool_delete_note,
    "kb_delete_source": _tool_delete_source,
    "kb_merge_source": _tool_merge_source,
    "kb_edit_segment": _tool_edit_segment,
    "kb_compile_wiki": _tool_compile_wiki,
    "kb_ingest_file": _tool_ingest_file,
    "kb_run_radar": _tool_run_radar,
    "kb_run_lint": _tool_run_lint,
    "kb_run_weekly": _tool_run_weekly,
    "kb_run_version_check": _tool_run_version_check,
    "kb_job_status": _tool_job_status,
}

_READ_HANDLERS = {
    "kb_search": _tool_search,
    "kb_list_sources": _tool_list_sources,
    "kb_read_note": _tool_read_note,
    "kb_read_segment": _tool_read_segment,
    "kb_get_bibtex": _tool_get_bibtex,
    "kb_list_categories": _tool_list_categories,
    "kb_latest_digest": _tool_latest_digest,
    "kb_paper_ask": _tool_paper_ask,
}

_READ_TOOLS = [
    {"name": "kb_search", "description": "在本地知识库中混合检索片段（向量+全文），返回带定位的原文片段。",
     "inputSchema": {"type": "object", "properties": {"query": {"type": "string"}, "k": {"type": "integer", "default": 8}},
                     "required": ["query"]}},
    {"name": "kb_list_sources", "description": "列出知识库中的来源（论文/文档），可按关键词过滤。",
     "inputSchema": {"type": "object", "properties": {"q": {"type": "string"}}}},
    {"name": "kb_read_note", "description": "读取一条知识笔记的完整 Markdown（含用户手写区）。修改前必须先读全文。",
     "inputSchema": {"type": "object", "properties": {"note_id": {"type": "string"}}, "required": ["note_id"]}},
    {"name": "kb_read_segment", "description": "按 segment_id 读取片段全文。",
     "inputSchema": {"type": "object", "properties": {"segment_id": {"type": "string"}}, "required": ["segment_id"]}},
    {"name": "kb_get_bibtex", "description": "取某来源的标准化 BibTeX。",
     "inputSchema": {"type": "object", "properties": {"source_id": {"type": "string"}}, "required": ["source_id"]}},
    {"name": "kb_list_categories", "description": "列出分类树及每个分类下的条目。",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "kb_latest_digest", "description": "取最近一次每日雷达推荐。",
     "inputSchema": {"type": "object", "properties": {"limit": {"type": "integer", "default": 10}}}},
    {"name": "kb_paper_ask", "description": "对某条雷达推荐论文做多轮追问（会话按推荐持久化；基于标题+摘要，已入库时自动含全文检索）。",
     "inputSchema": {"type": "object", "properties": {
         "rec_id": {"type": "string", "description": "推荐记录 id（kb_latest_digest 返回）"},
         "question": {"type": "string"},
         "session_id": {"type": "string", "description": "可选：上一次返回的 session_id，用于继续同一会话"}},
         "required": ["rec_id", "question"]}},
]

_WRITE_TOOLS = [
    {"name": "kb_create_note",
     "description": "新建知识笔记。content 为空则建标准骨架（7 个 auto 区）；"
                    "给了 content 则作为手写正文。note_type 可选 note/report/research。返回 note_id、path、rel_path、abs_path。",
     "inputSchema": {"type": "object", "properties": {
         "title": {"type": "string"},
         "source_ids": {"type": "array", "items": {"type": "string"}, "description": "关联来源 id（可选）"},
         "content": {"type": "string", "description": "手写正文（可选）"},
         "note_type": {"type": "string", "enum": ["note", "report", "research"], "description": "笔记类型（默认 note）"}}, "required": ["title"]}},
    {"name": "kb_write_note",
     "description": "整篇重写笔记 Markdown（必须含 frontmatter，先 kb_read_note 取当前全文再改）。"
                    "版本历史自动保留，返回 note_id、path、rel_path、abs_path。",
     "inputSchema": {"type": "object", "properties": {
         "note_id": {"type": "string"}, "markdown": {"type": "string"}}, "required": ["note_id", "markdown"]}},
    {"name": "kb_update_section",
     "description": "只替换笔记的某个 auto 区（overview/points/method/results/terms/connections/open_questions）。"
     "用户手写内容绝不被触碰。",
     "inputSchema": {"type": "object", "properties": {
         "note_id": {"type": "string"}, "key": {"type": "string"}, "content": {"type": "string"}},
         "required": ["note_id", "key", "content"]}},
    {"name": "kb_set_category", "description": "把来源或笔记移到指定分类（category_id 传空字符串表示取消归类）。",
     "inputSchema": {"type": "object", "properties": {
         "item_kind": {"type": "string", "enum": ["source", "note"]},
         "item_id": {"type": "string"},
         "category_id": {"type": "string"}}, "required": ["item_kind", "item_id", "category_id"]}},
    {"name": "kb_create_category", "description": "新建分类（可挂父分类）。",
     "inputSchema": {"type": "object", "properties": {
         "name": {"type": "string"}, "parent_id": {"type": "string"}, "description": {"type": "string"}}, "required": ["name"]}},
    {"name": "kb_merge_category", "description": "把 from_category_id 分类并入 into_category_id（子分类/条目/笔记一并迁移，原分类删除）。",
     "inputSchema": {"type": "object", "properties": {
         "from_category_id": {"type": "string"}, "into_category_id": {"type": "string"}},
         "required": ["from_category_id", "into_category_id"]}},
    {"name": "kb_delete_note", "description": "删除笔记（文件+DB+向量）。notes/ 内嵌 git 可恢复，删除前确认用户意图。",
     "inputSchema": {"type": "object", "properties": {"note_id": {"type": "string"}}, "required": ["note_id"]}},
    {"name": "kb_delete_source", "description": "删除来源（片段/向量/分类一并清理，笔记内引用自动改写）。删除前确认用户意图。",
     "inputSchema": {"type": "object", "properties": {"source_id": {"type": "string"}}, "required": ["source_id"]}},
    {"name": "kb_merge_source", "description": "把 duplicate_source_id 的来源并入 keep_source_id（去重合并）。",
     "inputSchema": {"type": "object", "properties": {
         "keep_source_id": {"type": "string"}, "duplicate_source_id": {"type": "string"}},
         "required": ["keep_source_id", "duplicate_source_id"]}},
    {"name": "kb_edit_segment", "description": "逐段纠错：修改某来源某段的文本并重嵌入向量。",
     "inputSchema": {"type": "object", "properties": {
         "source_id": {"type": "string"}, "seq": {"type": "integer"}, "text": {"type": "string"}},
         "required": ["source_id", "seq", "text"]}},
    {"name": "kb_compile_wiki", "description": "把分类编译为 Wiki 页（只读派生物，后台任务）。返回 job_id，用 kb_job_status 查询。",
     "inputSchema": {"type": "object", "properties": {"category_id": {"type": "string"}}, "required": ["category_id"]}},
    {"name": "kb_ingest_file",
     "description": "入库材料（本地文件路径、公网 URL 或 arXiv ID，支持 PDF/PPT/文本/音频）。后台任务：解析→去重→分段→笔记→分类。"
     "返回 job_id，用 kb_job_status 查询（result 含 source_id/note_id 或 duplicate_of）。",
     "inputSchema": {"type": "object", "properties": {
         "path": {"type": "string", "description": "本地文件绝对路径"},
         "url": {"type": "string", "description": "公网 URL（与 path/arxiv_id 三选一）"},
         "arxiv_id": {"type": "string", "description": "arXiv 论文 ID（如 2501.12345，与 path/url 三选一）"},
         "source_type": {"type": "string", "description": "可选：paper/slides/text/audio"},
         "external_id": {"type": "string", "description": "可选：arXiv id 等外部标识"}}, }},
    {"name": "kb_run_radar", "description": "触发每日论文雷达（抓取 arXiv/OpenReview/bioRxiv → 打分 → Digest）。后台任务，返回 job_id。",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "kb_run_lint", "description": "触发知识库体检（死链/孤儿/空节/矛盾/重复检测与修复）。后台任务，返回 job_id。",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "kb_run_weekly", "description": "触发周报（库内一周活动 → 综述笔记）。后台任务，返回 job_id。",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "kb_run_version_check", "description": "检查已入库 arXiv 来源是否有新版。后台任务，返回 job_id。",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "kb_job_status", "description": "查询后台任务状态（queued/running/done/failed）。done 时 result 为结构化结果，log_tail 为日志尾部。",
     "inputSchema": {"type": "object", "properties": {"job_id": {"type": "string"}}, "required": ["job_id"]}},
]


def _handle(method: str, params: dict | None, msg_id) -> dict | None:
    if method == "initialize":
        return {"jsonrpc": "2.0", "id": msg_id, "result": {
            "protocolVersion": "2024-11-05",
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "agentic-kb", "version": "0.2.0"},
        }}
    if method in ("notifications/initialized", "initialized", "notifications/cancelled"):
        return None
    if method == "tools/list":
        tools = list(_READ_TOOLS)
        if _writable():
            tools += _WRITE_TOOLS
        return {"jsonrpc": "2.0", "id": msg_id, "result": {"tools": tools}}
    if method == "tools/call":
        name = (params or {}).get("name", "")
        args = (params or {}).get("arguments", {}) or {}
        if name in _WRITE_HANDLERS and not _writable():
            return {"jsonrpc": "2.0", "id": msg_id,
                    "result": {"content": [{"type": "text", "text":
                        "写/任务工具未启用：请在 .env 设置 KB_MCP_WRITABLE=1"}],
                               "isError": True}}
        fn = _WRITE_HANDLERS.get(name) or _READ_HANDLERS.get(name)
        if not fn:
            return {"jsonrpc": "2.0", "id": msg_id,
                    "result": {"content": [{"type": "text", "text": f"unknown tool: {name}"}], "isError": True}}
        try:
            out = fn(args)
        except Exception as e:
            return {"jsonrpc": "2.0", "id": msg_id,
                    "result": {"content": [{"type": "text", "text": f"error: {e}"}], "isError": True}}
        # 工具级错误统一约定：handler 返回 {"error": ...} → 按 MCP 惯例标 isError，
        # 让客户端（OpenCode 等）把它呈现为失败而非成功文本
        try:
            payload = json.loads(out["content"][0]["text"])
            if isinstance(payload, dict) and "error" in payload:
                out = {**out, "isError": True}
        except (json.JSONDecodeError, KeyError, IndexError, TypeError):
            pass
        return {"jsonrpc": "2.0", "id": msg_id, "result": out}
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
