"""P1/P2 功能测试（全离线：mock LLM + hash 嵌入，网络函数一律 monkeypatch）。"""

from __future__ import annotations

import json
import time

import pytest

from app.core import db
from app.ingest import pipeline


def _ingest(data: bytes, name: str = "doc.md", **kw) -> dict:
    if isinstance(data, str):
        data = data.encode()
    res = pipeline.prepare(data, name, **kw)
    assert "duplicate_of" not in res
    return pipeline.run_ingest(res["source_id"], res["parsed"])


def _wait_done(run_row_get, timeout=15.0):
    t0 = time.time()
    while time.time() - t0 < timeout:
        r = run_row_get()
        if r and r["status"] in ("done", "failed"):
            return r
        time.sleep(0.1)
    raise AssertionError("task did not finish in time")


# ---------------- 周报 ----------------

def test_weekly_report_creates_report_note():
    from app.agents import report

    _ingest("# 材料A\n\n周报测试材料。\n".encode())
    out = report.run_weekly()
    assert out["week"]
    note = db.one("SELECT * FROM notes WHERE id=?", (out["note_id"],))
    assert note and note["type"] == "report" and note["title"].startswith("周报")
    md = db.one("SELECT 1 FROM note_versions WHERE note_id=?", (out["note_id"],))
    assert md  # 有版本记录
    # 幂等：同周再跑 → 同一个 note
    out2 = report.run_weekly()
    assert out2["note_id"] == out["note_id"]


# ---------------- lint ----------------

def test_lint_finds_dead_anchor_and_reconciles():
    from app.agents import lint
    from app.notes import service

    out = _ingest("# 标题\n\n正文一段。\n".encode())
    # 制造一条带死锚点的笔记
    note_id = out["note_id"]
    md = service.read_note(note_id)
    md += "\n\n这里有个死锚点 `[[@src:src_nope#99]]`。\n"
    service.persist_note(note_id, md, "user")

    r = lint.run()
    assert r["fresh"]["dead-anchor"] >= 1
    issues = db.q("SELECT * FROM lint_issues WHERE kind='dead-anchor' AND status='open'")
    assert any(i["target_id"] == note_id for i in issues)

    # 修掉死锚点 → 再跑应标记 fixed
    md2 = service.read_note(note_id).replace("[[@src:src_nope#99]]", "")
    service.persist_note(note_id, md2, "user")
    lint.run()
    assert not db.q("SELECT * FROM lint_issues WHERE kind='dead-anchor' AND status='open'")


def test_lint_api_run_and_ignore(client):
    _ingest("# L\n\nlint 接口测试。\n")
    r = client.post("/api/lint/run").json()
    assert r["job_id"]
    row = _wait_done(lambda: db.one("SELECT * FROM jobs WHERE id=?", (r["job_id"],)))
    assert row["status"] == "done"
    issues = client.get("/api/lint/issues").json()["issues"]
    assert isinstance(issues, list)
    if issues:
        iid = issues[0]["id"]
        assert client.post(f"/api/lint/issues/{iid}/ignore").json()["ok"]
        assert all(i["id"] != iid for i in client.get("/api/lint/issues").json()["issues"])


# ---------------- 版本跟踪 ----------------

def test_versiontrack_detects_new_version(monkeypatch):
    from app.discovery import versiontrack
    from app.discovery.sources import arxiv

    sid = _ingest("# V\n\n旧版本内容。\n", external_id="2401.12345")["source_id"]
    db.x("UPDATE sources SET meta=? WHERE id=?", (json.dumps({"arxiv_version": 1}), sid))

    monkeypatch.setattr(
        arxiv, "version_info",
        lambda aid: {"external_id": aid, "latest_version": 2, "abstract": "new abstract text"},
    )
    out = versiontrack.check_all()
    assert out["checked"] == 1 and out["updated"] == ["2401.12345"]
    meta = json.loads(db.one("SELECT meta FROM sources WHERE id=?", (sid,))["meta"])
    assert meta["arxiv_version"] == 2
    rec = db.one("SELECT * FROM recommendations WHERE run_id='version-check'")
    assert rec and "v2" in json.loads(rec["reasons"])["tldr"]


def test_version_updates_api(client, monkeypatch):
    from app.discovery import versiontrack
    from app.discovery.sources import arxiv

    sid = _ingest("# W\n\n版本 API。\n", external_id="2402.22222")["source_id"]
    db.x("UPDATE sources SET meta=? WHERE id=?", (json.dumps({"arxiv_version": 1}), sid))
    monkeypatch.setattr(arxiv, "version_info", lambda aid: {"latest_version": 3, "abstract": "x"})
    versiontrack.check_all()
    ups = client.get("/api/digest/updates").json()["updates"]
    assert any("v3" in u["tldr"] for u in ups)


# ---------------- 编译视图 ----------------

def test_compile_category_and_api(client):
    from app.agents import compile as comp

    sid = _ingest("# C\n\n编译测试材料，讲注意力。\n".encode())["source_id"]
    cid = client.post("/api/categories", json={"name": "编译主题"}).json()["id"]
    client.post("/api/categories/items/move", json={"item_kind": "source", "item_id": sid, "from_cat": "", "to_cat": cid})

    out = comp.compile_category(cid)
    assert out["rev"] == 1 and out["segments"] >= 1
    row = comp.get(cid)
    assert row["md"].strip()
    # 重新生成 → rev+1
    assert comp.compile_category(cid)["rev"] == 2

    g = client.get(f"/api/compile/{cid}").json()
    assert g["rev"] == 2
    # API 触发重生成
    r = client.post(f"/api/compile/{cid}").json()
    row2 = _wait_done(lambda: db.one("SELECT * FROM jobs WHERE id=?", (r["job_id"],)))
    assert row2["status"] == "done"
    assert comp.get(cid)["rev"] == 3


# ---------------- Deep Research ----------------

def test_research_end_to_end_offline(monkeypatch):
    from app.agents import research
    from app.discovery.sources import arxiv

    _ingest("# 已有材料\n\n本地库里关于 attention 的内容。\n".encode())
    monkeypatch.setattr(
        arxiv, "search",
        lambda q, limit=10: [
            {"external_id": "2501.99999", "title": "Mock Paper A", "authors": "X", "abstract": "a",
             "url": "u1", "pdf_url": "", "published": "2025-01-01", "venue": "arXiv", "category": "cs.CL"},
            {"external_id": "2501.99998", "title": "Mock Paper B", "authors": "Y", "abstract": "b",
             "url": "u2", "pdf_url": "", "published": "2025-01-01", "venue": "arXiv", "category": "cs.CL"},
        ],
    )
    run_id = research.start("attention 机制的脉络")
    out = research.run_research(run_id)
    assert out["subquestions"]
    note = db.one("SELECT * FROM notes WHERE id=?", (out["note_id"],))
    assert note and note["type"] == "research"
    row = db.one("SELECT * FROM research_runs WHERE id=?", (run_id,))
    assert row["status"] == "done" and row["note_id"] == out["note_id"]


def test_research_api(client, monkeypatch):
    from app.discovery.sources import arxiv

    monkeypatch.setattr(arxiv, "search", lambda q, limit=10: [])
    r = client.post("/api/research", json={"question": "测试研究问题"}).json()
    assert r["run_id"] and r["job_id"]
    row = _wait_done(lambda: db.one("SELECT * FROM research_runs WHERE id=?", (r["run_id"],)))
    assert row["status"] == "done"
    g = client.get(f"/api/research/{r['run_id']}").json()
    assert g["note_id"]
    assert any(x["question"] == "测试研究问题" for x in client.get("/api/research").json()["runs"])


# ---------------- MCP ----------------

def test_mcp_jsonrpc():
    from app import mcp

    r = mcp._handle("initialize", {}, 1)
    assert r["result"]["serverInfo"]["name"] == "agentic-kb"
    tools = mcp._handle("tools/list", {}, 2)["result"]["tools"]
    names = {t["name"] for t in tools}
    assert {"kb_search", "kb_read_note", "kb_get_bibtex", "kb_list_categories", "kb_read_segment"} <= names
    assert mcp._handle("notifications/initialized", {}, None) is None

    sid = _ingest("# M\n\nMCP 检索测试：量子纠错表面码。\n".encode())["source_id"]
    res = mcp._handle("tools/call", {"name": "kb_search", "arguments": {"query": "量子纠错"}}, 3)["result"]
    assert any(h["source_id"] == sid for h in json.loads(res["content"][0]["text"]))
    note = db.one("SELECT id FROM notes")
    res = mcp._handle("tools/call", {"name": "kb_read_note", "arguments": {"note_id": note["id"]}}, 4)["result"]
    assert "auto:begin" in res["content"][0]["text"]
    res = mcp._handle("tools/call", {"name": "kb_get_bibtex", "arguments": {"source_id": sid}}, 5)["result"]
    assert "title" in res["content"][0]["text"].lower() or "misc" in res["content"][0]["text"].lower()
    bad = mcp._handle("tools/call", {"name": "nope", "arguments": {}}, 6)["result"]
    assert bad["isError"]


# ---------------- 翻译 / 高亮 ----------------

def test_translate_caches_glossary(client):
    r1 = client.post("/api/sources/translate", json={"text": "self-attention"}).json()
    assert r1["zh"] and r1["cached"] is False
    r2 = client.post("/api/sources/translate", json={"text": "self-attention"}).json()
    assert r2["cached"] is True and r2["zh"] == r1["zh"]
    assert db.one("SELECT * FROM glossary WHERE term='self-attention'")


def test_highlights_roundtrip(client):
    sid = _ingest("# H\n\n高亮测试段落。\n".encode())["source_id"]
    r = client.post(f"/api/sources/{sid}/highlights", json={"seq": 0, "note_id": ""}).json()
    assert r["id"]
    hs = client.get(f"/api/sources/{sid}/highlights").json()["highlights"]
    assert len(hs) == 1 and hs[0]["text"]
    # 指向不存在片段 → 404
    assert client.post(f"/api/sources/{sid}/highlights", json={"seq": 99}).status_code == 404


# ---------------- 全局问答 ----------------

def test_global_qa_api(client):
    _ingest("# G\n\n全局问答材料：归一化层的作用。\n".encode())
    r = client.post("/api/qa/global", json={"question": "库里关于归一化有什么？"})
    assert r.status_code == 200
    body = r.text
    assert "event: done" in body
    msg = db.one("SELECT * FROM qa_messages WHERE role='assistant' ORDER BY ts DESC LIMIT 1")
    assert msg and json.loads(msg["scope"]).get("global") is True
    assert msg["content"]


def test_global_agent_offline():
    from app.qa import agent

    _ingest("# G2\n\n另一份全局材料。\n".encode())
    out = agent.global_ask("任意问题")
    assert out["answer"]
    assert any(s["name"].startswith("map:") for s in out["steps"])


# ---------------- 推送 / 多源雷达 ----------------

def test_push_noop_when_unconfigured():
    from app import push

    out = push.send("标题", "内容")
    assert out["sent"] == []
    ev = db.one("SELECT * FROM events WHERE action='push-none' ORDER BY id DESC")
    assert ev


def test_radar_multi_source_dispatch(monkeypatch):
    from app.discovery import sources as srcs

    monkeypatch.setattr(srcs, "_fetch_one", lambda name, cats, limit: [
        {"external_id": f"{name}:1", "title": "来自 " + name, "authors": "", "abstract": "",
         "url": "", "pdf_url": "", "published": "", "venue": name, "category": ""}
    ])
    monkeypatch.setattr("app.config.settings.radar_sources", ["arxiv", "openreview", "biorxiv"])
    papers = srcs.fetch_all(["cs.CL"], limit=30)
    assert {p["external_id"] for p in papers} == {"arxiv:1", "openreview:1", "biorxiv:1"}

    kept = srcs.apply_ignores(
        [{"title": "A Survey of Foo", "authors": ""}, {"title": "Bar", "authors": "Evil Corp"}],
        ["*foo*", "*evil*"],
    )
    assert kept == []


# ---------------- 音频 / 解析器 ----------------

def test_audio_detect_and_missing_dep(client):
    from app.ingest import parsers

    assert parsers.detect_type("talk.mp3") == "audio"
    try:
        import faster_whisper  # noqa: F401
        have_dep = True
    except ImportError:
        have_dep = False
    if not have_dep:
        # 依赖缺失：应给出友好的安装指引（而不是裸 ImportError）
        with pytest.raises(RuntimeError, match=r"faster-whisper|local"):
            parsers.parse(b"fake-audio-bytes", "talk.mp3")
    # 依赖已安装（--extra local）：fake 字节无法转写且错误类型随 av 版本而变，
    # 真实音频转写由集成环境覆盖，此处不再断言。


def test_mislabeled_pdf_falls_back_to_text():
    from app.ingest import parsers

    r = parsers.parse("# T\n\n不是 PDF 的字节。\n".encode(), "fake.pdf")
    assert r.segments and r.segments[0].text


def test_pptx_vlm_disabled_is_noop():
    """未配置 VLM 时 pptx 解析不产生图注、不报错。"""
    from app.ingest.parsers import pptx

    pptx.MAX_VLM_IMAGES = 6
    assert pptx._vision_caption(b"fake-png", "png") == ""
