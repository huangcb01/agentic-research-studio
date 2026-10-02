"""独立审查第二轮（2026-10-02）修复回归测试（全离线：mock LLM + hash 嵌入）。

BUG 类测试在修复前必须失败（RED），guard 类测试在修复前后都应通过。
"""

from __future__ import annotations

import inspect
import json
import threading
import time

import httpx
import pytest

import app.config as cfg
from app.core import db


def _ingest(data: bytes, name: str = "doc.md", **kw) -> dict:
    from app.ingest import pipeline

    if isinstance(data, str):
        data = data.encode()
    res = pipeline.prepare(data, name, **kw)
    assert "duplicate_of" not in res, res
    return pipeline.run_ingest(res["source_id"], res["parsed"])


# ---------------- P1-1 compile 占位符数量错配 ----------------


def test_compile_category_multi_source():
    """1 分类 + 2 来源：占位符按 cids 生成却绑定 sids/nids，之前必 ProgrammingError。"""
    from app.agents import compile as comp
    from app.classify import tree

    a = _ingest("# 编译甲\n\n甲的内容段落。\n")
    b = _ingest("# 编译乙\n\n乙的内容段落。\n")
    cid = tree.create_category("编译测试类")
    tree._assign("source", a["source_id"], cid, "auto")
    tree._assign("source", b["source_id"], cid, "auto")
    out = comp.compile_category(cid)
    assert out["segments"] >= 2, "两个来源的片段都应收进编译上下文"
    got = comp.get(cid)
    assert got and got["md"]


# ---------------- P1-2 recluster 空壳分类 + 手动归属 ----------------


def test_recluster_cleans_empty_and_keeps_manual():
    from app.classify import tree

    a = _ingest("# 聚类源甲\n\n甲内容。\n")
    _ingest("# 聚类源乙\n\n乙内容。\n")
    # 手动把来源甲挂进"手动区"（user 归属）
    m = tree.create_category("手动区")
    tree.move_item("source", a["source_id"], "", m)

    tree.recluster()

    # 1) 空壳清理：没有条目且未锁定的旧分类应被删除
    for c in db.q("SELECT * FROM categories"):
        if c["user_locked"]:
            continue
        n = db.one("SELECT COUNT(*) c FROM category_items WHERE category_id=?", (c["id"],))["c"]
        assert n > 0, f"残留空分类: {c['name']}"
    # 2) 手动归属保留
    assert db.one(
        "SELECT 1 FROM category_items WHERE category_id=? AND item_kind='source' AND item_id=? AND origin='user'",
        (m, a["source_id"]),
    ), "手动（user）归属被 recluster 清掉了"
    # 3) 笔记外键不悬空
    for nrow in db.q("SELECT id, category_id FROM notes"):
        if nrow["category_id"]:
            assert db.one("SELECT 1 FROM categories WHERE id=?", (nrow["category_id"],)), \
                f"note {nrow['id']} 的 category_id 悬空"


# ---------------- P1-3 上传阻塞事件循环 ----------------


def test_upload_prepare_off_event_loop(client, monkeypatch):
    """prepare（CPU 密集的解析）必须在线程池跑，不能阻塞事件循环。"""
    from app.ingest import pipeline

    info: dict = {}
    orig = pipeline.prepare

    def spy(data, filename, source_type="", external_id=""):
        info["thread"] = threading.current_thread().name
        return orig(data, filename, source_type, external_id)

    monkeypatch.setattr(pipeline, "prepare", spy)
    r = client.post(
        "/api/sources/upload",
        files={"file": ("上传线程.md", "# 上传线程\n\n正文。\n".encode(), "text/markdown")},
        data={"source_type": "text"},
    )
    assert r.status_code == 200, r.text
    # asyncio.to_thread 走 loop 默认线程池，线程名以 ThreadPoolExecutor 开头
    assert info["thread"].startswith("ThreadPoolExecutor"), (
        f"prepare 运行在 {info['thread']}，会阻塞事件循环"
    )


# ---------------- P2-4 SSRF 重定向跟随 ----------------


def test_ssrf_redirect_blocked(client, monkeypatch):
    """公网 URL 302 到内网：必须拒绝，不能跟随重定向落到内网。"""
    import app.api.sources as s

    calls: list[str] = []

    class _R:
        def __init__(self, status, headers=None, content=b""):
            self.status_code = status
            self.headers = headers or {}
            self.content = content
            self.url = "http://public.example/x"

        def raise_for_status(self):
            if self.status_code >= 400:
                raise httpx.HTTPStatusError(
                    "s", request=httpx.Request("GET", "http://x"),
                    response=httpx.Response(self.status_code, request=httpx.Request("GET", "http://x")),
                )

    def fake_get(url, **kw):
        calls.append(url)
        if url.startswith("http://public.example"):
            if kw.get("follow_redirects"):
                # 模拟 httpx 跟随 302 → 落到内网
                calls.append("http://127.0.0.1:9999/steal")
                return _R(200, {"content-type": "text/plain"}, b"SECRET")
            return _R(302, {"location": "http://127.0.0.1:9999/steal"})
        raise AssertionError(f"directly fetched non-public URL: {url}")

    # 首跳公网校验单测不覆盖（离线环境无法解析公网域名），只测重定向环路；
    # 每跳校验走真实 netguard（127.0.0.1 是 IP 字面量，无需 DNS）
    monkeypatch.setattr(s, "_assert_public_url", lambda url: None)
    monkeypatch.setattr(s.httpx, "get", fake_get)
    r = client.post("/api/sources/url", json={"url": "http://public.example/x.pdf"})
    assert r.status_code == 400, (r.status_code, r.text)
    assert not any("127.0.0.1" in c for c in calls), f"跟随到了内网: {calls}"


# ---------------- P2-6 设置覆盖白名单 ----------------


def test_load_overrides_whitelist(monkeypatch):
    """settings.json 只能覆盖 _EDITABLE 白名单内的键（防止 auth_enabled 等被同步文件改写）。"""
    from app.api import admin
    from app.core import paths

    monkeypatch.setattr(cfg.settings, "digest_size", 8)
    monkeypatch.setattr(cfg.settings, "auth_enabled", True)
    p = paths.state_dir() / "settings.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({
        "digest_size": 5,
        "auth_enabled": False,   # 非白名单：不得生效
        "data_dir": "/tmp/hack",  # 非白名单：不得生效
        "is_primary": False,     # 非白名单（每机 .env）：不得生效
        "totally_unknown_key": 123,
    }), encoding="utf-8")

    admin.load_overrides()
    assert cfg.settings.digest_size == 5, "白名单内的键应生效"
    assert cfg.settings.auth_enabled is True, "auth_enabled 被 settings.json 改写了"
    assert cfg.settings.data_dir != "/tmp/hack"
    assert cfg.settings.is_primary is True


# ---------------- P4-18 敏感键脱敏 ----------------


def test_masked_settings(client, monkeypatch):
    monkeypatch.setattr(cfg.settings, "s2_api_key", "sk-s2secret123456789")
    monkeypatch.setattr(cfg.settings, "push_feishu_webhook", "https://hook.example.com/token/secret-99")
    out = client.get("/api/admin/settings").json()["settings"]
    assert "123456789" not in str(out["s2_api_key"]), "s2_api_key 明文外泄"
    assert "secret-99" not in str(out["push_feishu_webhook"]), "feishu webhook 明文外泄"


# ---------------- P4-19 ?token= 仅限 file 子资源 ----------------


def test_token_query_param_only_for_file(client, monkeypatch):
    monkeypatch.setattr(cfg.settings, "auth_enabled", True)
    monkeypatch.setattr(cfg.settings, "auth_password", "pw1")
    tok = client.post("/api/admin/login", json={"password": "pw1"}).json()["token"]
    out = _ingest("# 内联二\n\n正文内容。\n")

    r = client.get(f"/api/sources/{out['source_id']}/file?inline=1&token={tok}")
    assert r.status_code == 200, "file 子资源应接受 ?token="
    r2 = client.get("/api/admin/settings?token=" + tok)
    assert r2.status_code == 401, "非 file 端点不应接受查询参数 token"


# ---------------- P2-5 research pdf_url 公网校验 ----------------


def test_research_rejects_private_pdf_url(monkeypatch):
    """pdf_url 来自外部 API，下载前必须过公网校验；拒绝时跳过并记事件。"""
    from app.agents import research

    calls: list[str] = []

    def fake_get(url, **kw):
        calls.append(url)
        raise AssertionError(f"downloaded unvalidated url: {url}")

    monkeypatch.setattr(httpx, "get", fake_get)
    papers = [{
        "external_id": "s2:abc", "title": "t", "authors": "", "abstract": "",
        "url": "https://x/p", "pdf_url": "http://127.0.0.1:9999/steal.pdf",
    }]
    new = research._ingest_papers(papers)
    assert new == []
    assert calls == [], "未校验的私网 pdf_url 被直接下载了"
    assert db.q("SELECT action FROM events WHERE action='research-ingest-fail'"), "跳过必须记事件"


# ---------------- P2-7 冲突消解锁 TTL ----------------


def test_sync_lock_stale_stealable():
    from app.agents import sync_resolver
    from app.sync import gitnotes

    lock = gitnotes.repo_dir() / sync_resolver.RESOLVING_LOCK
    lock.parent.mkdir(parents=True, exist_ok=True)
    try:
        lock.write_text(json.dumps({"pid": 99999, "ts": time.time() - 660}), encoding="utf-8")
        assert sync_resolver._acquire_lock() is True, "陈旧锁（>10 分钟）应可抢占"
    finally:
        sync_resolver._release_lock()
    # 新鲜锁仍被尊重
    lock.write_text(json.dumps({"pid": 99999, "ts": time.time()}), encoding="utf-8")
    try:
        assert sync_resolver._acquire_lock() is False, "新鲜锁应阻止并发消解"
    finally:
        sync_resolver._release_lock()


# ---------------- P3-10 工具异常回喂模型 ----------------


def test_runtime_tool_error_feeds_model(monkeypatch):
    """execute 抛异常时应回喂 error 给模型自愈，而不是炸掉整个 agent 循环。"""
    import app.core.llm as L
    from app.agents import runtime

    class _FakeLLM:
        def __init__(self):
            self.n = 0

        def chat(self, messages, tools=None, **kw):
            self.n += 1
            if self.n == 1:
                return L.LLMResult(tool_calls=[L.ToolCall("boom", {})])
            return L.LLMResult(content="最终答案")

    fake = _FakeLLM()
    monkeypatch.setattr(L, "get_strong", lambda: fake)

    calls: list[str] = []

    def execute(name, args, ctx):
        calls.append(name)
        if name == "boom":
            raise ValueError("tool exploded")
        return "ok", None

    out = runtime.run("sys", "q", [], execute, max_turns=4)
    assert calls == ["boom"]
    assert out["answer"] == "最终答案", f"工具异常应回喂模型继续，实际: {out}"
    assert not out.get("truncated")


# ---------------- P3-9 调度器错过补偿 ----------------


def test_scheduler_misfire_grace(client):
    """长任务（雷达等）错过触发窗口时应在宽限期内补跑，而不是丢弃。"""
    import app.scheduler.jobs as J

    assert J._s is not None
    j = J._s.get_job("radar")
    assert j is not None
    assert (j.misfire_grace_time or 0) >= 60, "misfire_grace_time 太短，休眠/卡顿会丢任务"
    assert j.coalesce is True


# ---------------- P3-13 分类 LLM 失败雪崩 ----------------


def test_classify_llm_failure_no_snowball(monkeypatch):
    """分类 LLM 持续失败时，不应每次入库各建一个分类，而应落入固定的待分类桶。"""
    import app.core.llm as L
    from app.classify import tree

    class _Boom:
        def chat(self, *a, **kw):
            raise RuntimeError("llm gateway down")

    monkeypatch.setattr(L, "get_cheap", lambda: _Boom())
    tree.create_category("已有主题")
    _ingest("# 雪崩甲\n\n甲内容。\n")
    n1 = db.one("SELECT COUNT(*) c FROM categories")["c"]
    b = _ingest("# 雪崩乙\n\n乙内容。\n")
    n2 = db.one("SELECT COUNT(*) c FROM categories")["c"]
    assert n2 == n1, f"LLM 失败导致分类雪崩（{n1} → {n2}）"
    row = db.one(
        "SELECT c.name FROM category_items ci JOIN categories c ON c.id=ci.category_id "
        "WHERE ci.item_kind='source' AND ci.item_id=?",
        (b["source_id"],),
    )
    assert row and "待分类" in (row["name"] or ""), "LLM 失败应落入固定的待分类"


# ---------------- P4-16 旧式 arXiv id ----------------


def test_versiontrack_old_style_arxiv_id():
    from app.discovery import versiontrack

    db.x(
        "INSERT INTO sources(id,type,title,authors,external_id,dedup_key,url,status,meta,created_at) "
        "VALUES (?,?,?,?,?,?,?,?,?,?)",
        ("src_oldstyle", "paper", "old", "a", "cs/0301001", "k-oldstyle", "u", "ready", "{}", db.utcnow()),
    )
    ids = {s["id"] for s in versiontrack._tracked_sources()}
    assert "src_oldstyle" in ids, "旧式 arXiv id（cs/0301001）应纳入版本跟踪"


def test_bibtex_old_style_arxiv(monkeypatch):
    from app.notes import bibtex

    seen: dict = {}

    def fake_arxiv(aid):
        seen["aid"] = aid
        return {"title": "Old Paper", "author": "Old Author", "year": "2003",
                "abstract": "x", "url": f"https://arxiv.org/abs/{aid}"}

    monkeypatch.setattr(bibtex, "_arxiv", fake_arxiv)
    fields = bibtex.fetch_fields({"external_id": "cs/0301001", "title": "T", "authors": "A", "url": ""})
    assert seen.get("aid") == "cs/0301001", "旧式 arXiv id 未走 arXiv 元数据抓取"
    assert fields.get("year") == "2003"


# ---------------- P3-8 list_sources 正确性 guard ----------------


def test_list_sources_counts_and_categories(client):
    from app.classify import tree

    a = _ingest("# 批量甲\n\n甲一。\n\n甲二。\n")
    b = _ingest("# 批量乙\n\n丙。\n")
    c = tree.create_category("批量分类")
    tree._assign("source", a["source_id"], c, "user")
    out = client.get("/api/sources").json()["sources"]
    ra = next(s for s in out if s["id"] == a["source_id"])
    rb = next(s for s in out if s["id"] == b["source_id"])
    assert "批量分类" in ra["categories"]
    assert ra["n_segments"] >= 2
    assert rb["n_segments"] >= 1
    assert "批量分类" not in rb["categories"]


# ---------------- P4-20 启动保留策略 ----------------


def test_retention_policy():
    for i in range(250):
        db.x("INSERT INTO jobs(id, kind, agent, status, progress, log, created_at) VALUES (?,?,?,?,0,'',?)",
             (f"j_ret_{i}", "ingest", "", "done", db.utcnow()))
    for i in range(5500):
        db.x("INSERT INTO events(actor, action, target, payload, ts) VALUES (?,?,?,?,?)",
             ("system", f"act-{i}", "", "{}", db.utcnow()))
    db.x(
        "INSERT INTO notes(id, title, md_path, type, category_id, status, created_at, updated_at) "
        "VALUES (?,?,?,?,?,?,?,?)",
        ("n_ret", "t", "notes/n_ret.md", "note", "", "ready", db.utcnow(), db.utcnow()),
    )
    for i in range(30):
        db.x("INSERT INTO note_versions(id, note_id, rev, content, actor, ts) VALUES (?,?,?,?,?,?)",
             (f"nv_{i}", "n_ret", i, "x", "user", db.utcnow()))
    db.apply_retention()
    assert db.one("SELECT COUNT(*) c FROM jobs")["c"] == 200
    assert db.one("SELECT COUNT(*) c FROM events")["c"] == 5000
    assert db.one("SELECT COUNT(*) c FROM note_versions WHERE note_id=?", ("n_ret",))["c"] == 20


# ---------------- P4-21 utcnow 单一实现 ----------------


def test_utcnow_single_definition():
    from app.core import util

    assert db.utcnow is util.utcnow, "db.utcnow 与 util.utcnow 必须同一实现"


# ---------------- P4-21 未知扩展名默认 text ----------------


def test_detect_stype_fallback_text():
    from app.ingest import pipeline

    assert pipeline._detect_stype("a.pdf", "") == "paper"
    assert pipeline._detect_stype("a.pptx", "") == "slides"
    assert pipeline._detect_stype("notes.docx", "") == "text", "未知扩展名应按 text 兜底而不是 paper"
    assert pipeline._detect_stype("x.bin", "webpage") == "webpage"


# ---------------- P4-17 gitnotes 显式 UTF-8 ----------------


def test_gitnotes_explicit_utf8():
    from app.sync import gitnotes

    src = inspect.getsource(gitnotes._git)
    assert 'encoding="utf-8"' in src, "Windows GBK 控制台下 text=True 会 UnicodeDecodeError"


# ---------------- P3-12 会话消息排序稳定性 ----------------


def test_qa_session_messages_ordered_by_rowid():
    from app.api import qa

    assert "rowid" in inspect.getsource(qa.get_session), "同秒多条消息需 rowid 兜底排序"


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(pytest.main([__file__, "-v"]))
