"""MCP 写/任务工具：token 门控、写路径（与 Web 共用 persist_note）、用户区保护、worker 任务端到端。"""

from __future__ import annotations

import json
import time


def _call(name: str, args: dict | None = None, msg_id: int = 1) -> dict:
    from app import mcp

    resp = mcp._handle("tools/call", {"name": name, "arguments": args or {}}, msg_id)
    assert resp and "result" in resp, resp
    return resp["result"]


def _result(resp: dict):
    assert not resp.get("isError"), resp
    return json.loads(resp["content"][0]["text"])


def _tool_names() -> list[str]:
    from app import mcp

    resp = mcp._handle("tools/list", None, 1)
    return [t["name"] for t in resp["result"]["tools"]]


def _enable_writable(monkeypatch) -> None:
    monkeypatch.setattr("app.config.settings.mcp_writable", True)
    monkeypatch.setattr("app.config.settings.mcp_token", "test-token")
    monkeypatch.setenv("KB_MCP_TOKEN", "test-token")


def test_readonly_without_token(kb_env, monkeypatch):
    monkeypatch.delenv("KB_MCP_TOKEN", raising=False)
    names = _tool_names()
    assert "kb_search" in names
    assert "kb_create_note" not in names and "kb_run_radar" not in names
    assert _call("kb_create_note", {"title": "x"})["isError"]


def test_wrong_token_stays_readonly(kb_env, monkeypatch):
    monkeypatch.setattr("app.config.settings.mcp_writable", True)
    monkeypatch.setattr("app.config.settings.mcp_token", "real-token")
    monkeypatch.setenv("KB_MCP_TOKEN", "wrong-token")
    assert "kb_create_note" not in _tool_names()


def test_note_lifecycle_and_user_content_protection(kb_env, monkeypatch):
    _enable_writable(monkeypatch)
    from app.core import db
    from app.notes import service

    # 创建带手写内容的笔记（返回值含 path / rel_path / abs_path）
    r = _result(_call("kb_create_note", {"title": "测试笔记", "content": "用户自己的文字"}))
    nid = r["note_id"]
    assert r["path"] == service.note_rel(nid)
    assert r["abs_path"] == service.note_path(nid).resolve().as_posix()
    assert r["rel_path"]
    assert service.note_path(nid).resolve().is_file()
    md = service.read_note(nid)
    assert "用户自己的文字" in md

    # update_section 只动 auto 区：用户文字必须逐字节保留
    u = _result(_call("kb_update_section", {"note_id": nid, "key": "overview", "content": "AI 概述 v2"}))
    assert u["abs_path"] == service.note_path(nid).resolve().as_posix()
    md2 = service.read_note(nid)
    assert "AI 概述 v2" in md2 and "用户自己的文字" in md2
    assert md2.count("用户自己的文字") == 1

    # 非法 auto 键被拒
    assert _call("kb_update_section", {"note_id": nid, "key": "hacker", "content": "x"})["isError"]

    # write_note 整篇重写（必须带 frontmatter）；改标题后返回搬家后的新路径
    assert _call("kb_write_note", {"note_id": nid, "markdown": "没有 frontmatter"})["isError"]
    md3 = md2.replace("用户自己的文字", "用户改过的文字").replace("title: 测试笔记", "title: 测试笔记改名")
    w = _result(_call("kb_write_note", {"note_id": nid, "markdown": md3}))
    assert w["path"] == service.note_rel(nid)
    assert w["abs_path"] == service.note_path(nid).resolve().as_posix()
    assert "测试笔记改名" in w["path"] and "测试笔记改名" in w["abs_path"]
    assert "用户改过的文字" in service.read_note(nid)

    # 版本历史落地（persist_note 同一通道）
    n_ver = db.one("SELECT COUNT(*) c FROM note_versions WHERE note_id=?", (nid,))["c"]
    assert n_ver >= 3

    # 分类：建类 → 归类 → 移出
    cid = _result(_call("kb_create_category", {"name": "测试分类"}))["category_id"]
    _result(_call("kb_set_category", {"item_kind": "note", "item_id": nid, "category_id": cid}))
    assert db.one("SELECT category_id FROM notes WHERE id=?", (nid,))["category_id"] == cid
    _result(_call("kb_set_category", {"item_kind": "note", "item_id": nid, "category_id": ""}))
    assert db.one("SELECT category_id FROM notes WHERE id=?", (nid,))["category_id"] == ""
    assert _call("kb_set_category", {"item_kind": "note", "item_id": nid, "category_id": "c_no"})["isError"]

    # 分类合并：子分类/条目/笔记一并迁移
    cid2 = _result(_call("kb_create_category", {"name": "重复分类"}))["category_id"]
    _result(_call("kb_set_category", {"item_kind": "note", "item_id": nid, "category_id": cid2}))
    _result(_call("kb_merge_category", {"from_category_id": cid2, "into_category_id": cid}))
    assert not db.one("SELECT id FROM categories WHERE id=?", (cid2,))
    assert db.one("SELECT category_id FROM notes WHERE id=?", (nid,))["category_id"] == cid
    assert _call("kb_merge_category", {"from_category_id": cid, "into_category_id": cid})["isError"]

    # 删除：文件 + DB 行消失
    _result(_call("kb_delete_note", {"note_id": nid}))
    assert not service.note_path(nid).exists()
    assert not db.one("SELECT id FROM notes WHERE id=?", (nid,))


def test_edit_segment_reembeds(kb_env, monkeypatch):
    _enable_writable(monkeypatch)
    from app.core import db

    db.x("INSERT INTO sources(id, type, title, authors, external_id, dedup_key, url, status, meta, created_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
         ("src_test1", "paper", "T", "", "", "ck", "", "ready", "{}", "2026-01-01T00:00:00Z"))
    db.x("INSERT INTO segments(id, source_id, seq, kind, heading_path, locator, text, hash) VALUES (?,?,?,?,?,?,?,?)",
         ("seg_test1", "src_test1", 0, "text", "", "{}", "原文文本", "h0"))
    r = _result(_call("kb_edit_segment", {"source_id": "src_test1", "seq": 0, "text": "纠错后的文本"}))
    assert r["segment_id"] == "seg_test1"
    assert db.one("SELECT text FROM segments WHERE id='seg_test1'")["text"] == "纠错后的文本"
    assert _call("kb_edit_segment", {"source_id": "src_test1", "seq": 9, "text": "x"})["isError"]


def test_create_research_note_type(kb_env, monkeypatch):
    _enable_writable(monkeypatch)
    from app.core import db
    from app.notes import service

    result = _result(_call("kb_create_note", {"title": "研究笔记", "note_type": "research"}))
    assert result["note_type"] == "research"
    assert result["abs_path"] == service.note_path(result["note_id"]).resolve().as_posix()
    assert db.one("SELECT type FROM notes WHERE id=?", (result["note_id"],))["type"] == "research"


def test_kbstat_snapshot(kb_env):
    from app import kbstat

    snap = kbstat.snapshot()
    assert snap["counts"]["sources"] >= 0
    assert "latest_digest" in snap and "recent_events" in snap and "recent_jobs" in snap
    json.dumps(snap, default=str)  # 面板数据必须可 JSON 序列化


def test_scheduler_disabled_flag(kb_env, monkeypatch):
    monkeypatch.setattr("app.config.settings.scheduler_enabled", False)
    from app.scheduler import jobs as sched

    old = sched._s
    sched._s = None
    try:
        assert sched.start() is None
    finally:
        sched._s = old


def test_ingest_worker_e2e(kb_env, tmp_path, monkeypatch):
    """MCP 触发 detached worker 入库：queued → done，来源 ready、笔记生成。"""
    _enable_writable(monkeypatch)
    # worker 是独立子进程：conftest 的进程内 patch 传不过去，用 env 显式隔离（env 优先于 .env）
    monkeypatch.setenv("KB_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("KB_LLM_STRONG_BASE_URL", "")
    monkeypatch.setenv("KB_LLM_CHEAP_BASE_URL", "")
    monkeypatch.setenv("KB_EMBED_MODE", "hash")

    from app.core import db

    f = tmp_path / "sample-paper.md"
    f.write_text("# 样例论文\n\n这是入库流水线测试段落，包含若干技术细节与实验结论。\n", encoding="utf-8")
    r = _result(_call("kb_ingest_file", {"path": str(f)}))
    job_id = r["job_id"]
    st = None
    deadline = time.time() + 90
    while time.time() < deadline:
        st = _result(_call("kb_job_status", {"job_id": job_id}))
        if st["status"] in ("done", "failed"):
            break
        time.sleep(0.5)
    assert st is not None and st["status"] == "done", (st or {}).get("log_tail", "timeout")
    assert st["result"]["segments"] > 0
    assert db.one("SELECT status FROM sources WHERE id=?", (st["result"]["source_id"],))["status"] == "ready"
    assert db.one("SELECT id FROM notes WHERE id=?", (st["result"]["note_id"],))
    # 重复入库 → duplicate 命中，不再建来源
    r2 = _result(_call("kb_ingest_file", {"path": str(f)}))
    st2 = None
    deadline = time.time() + 90
    while time.time() < deadline:
        st2 = _result(_call("kb_job_status", {"job_id": r2["job_id"]}))
        if st2["status"] in ("done", "failed"):
            break
        time.sleep(0.5)
    assert st2["status"] == "done" and st2["result"].get("duplicate_of")
    assert _call("kb_job_status", {"job_id": "nope"})["isError"]
