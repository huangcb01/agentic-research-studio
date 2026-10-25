"""独立审查报告（2026-10-02）修复回归测试（全离线：mock LLM + hash 嵌入）。

逐项判定见 docs/bug-20261002-review-fixes.md。
BUG 类测试在修复前必须失败（RED），guard 类测试在修复前后都应通过。
"""

from __future__ import annotations

import inspect
import json
import threading
import time
from pathlib import Path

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


# ---------------- P0-1 MCP 路径穿越 ----------------


def test_mcp_read_note_rejects_path_traversal():
    from app import mcp

    out = _ingest("# t\n\nbody.\n")
    secret = Path(cfg.settings.data_dir).parent / "SECRET-TRAVERSAL.md"
    secret.write_text("TOPSECRET-XYZ-123", encoding="utf-8")
    resp = mcp._handle("tools/call", {"name": "kb_read_note", "arguments": {"note_id": "../../SECRET-TRAVERSAL"}}, 1)
    text = resp["result"]["content"][0]["text"]
    assert "TOPSECRET-XYZ-123" not in text, "MCP read_note 发生了路径穿越"
    # 合法笔记仍可读取
    resp2 = mcp._handle("tools/call", {"name": "kb_read_note", "arguments": {"note_id": out["note_id"]}}, 2)
    assert resp2["result"]["content"][0]["text"]


# ---------------- P0-3 store.resolve 同级目录前缀逃逸 ----------------


def test_store_resolve_rejects_sibling_prefix():
    from app.core import store

    data = Path(cfg.settings.data_dir)
    evil = data.parent / f"{data.name}-evil"
    evil.mkdir(parents=True, exist_ok=True)
    (evil / "secret.txt").write_text("EVIL", encoding="utf-8")
    with pytest.raises(ValueError):
        store.resolve(f"../{data.name}-evil/secret.txt")
    # 合法路径不受影响（notes/ 由 paths 保证存在）
    from app.core import paths

    paths.notes_dir()
    assert store.resolve("notes").is_dir()
    assert store.resolve("notes").is_relative_to(data)


# ---------------- P0-2 SSRF + 上传体积上限 ----------------


def test_url_ssrf_blocked(client):
    for url in (
        "http://127.0.0.1:9/x.pdf",
        "http://169.254.169.254/latest/meta-data/",
        "http://[::1]/x",
        "http://10.0.0.5/x.pdf",
        "file:///etc/passwd",
    ):
        r = client.post("/api/sources/url", json={"url": url})
        assert r.status_code == 400, (url, r.status_code, r.text)


def test_upload_size_limit(client, monkeypatch):
    import app.api.sources as s

    monkeypatch.setattr(s, "MAX_UPLOAD_BYTES", 1024, raising=False)
    files = {"file": ("big.txt", b"x" * 2048, "text/plain")}
    r = client.post("/api/sources/upload", files=files, data={"source_type": "text"})
    assert r.status_code == 413, (r.status_code, r.text)


# ---------------- P1-4 arXiv 版本跟踪 ----------------

ARXIV_XML = """<feed xmlns="http://www.w3.org/2005/Atom"
      xmlns:arxiv="http://arxiv.org/schemas/atom">
  <entry>
    <id>http://arxiv.org/abs/2301.00001v3</id>
    <title>Version Test Paper</title>
    <summary>An abstract for version testing.</summary>
    <author><name>Alice Smith</name></author>
    <published>2023-01-01T00:00:00Z</published>
    <arxiv:primary_category term="cs.CL"/>
  </entry>
</feed>"""


def test_arxiv_parse_atom_keeps_version():
    import app.discovery.sources.arxiv as ax

    entries = ax.parse_atom(ARXIV_XML)
    assert entries[0]["external_id"] == "2301.00001"
    assert entries[0]["latest_version"] == 3


def test_arxiv_version_info_end_to_end(monkeypatch):
    """只 mock httpx，不 mock version_info：验证真实解析链路的版本号。"""
    import app.discovery.sources.arxiv as ax

    class _R:
        text = ARXIV_XML

        def raise_for_status(self):
            pass

    monkeypatch.setattr(ax.httpx, "get", lambda url, **kw: _R())
    info = ax.version_info("2301.00001")
    assert info.get("latest_version") == 3, f"version_info 应报告 v3，实际 {info}"


# ---------------- P1-5 / P2-9 source_ids 落列 ----------------


def test_note_source_ids_column_after_ingest():
    out = _ingest("# 标题C\n\n内容。\n")
    row = db.one("SELECT source_ids FROM notes WHERE id=?", (out["note_id"],))
    assert json.loads(row["source_ids"]) == [out["source_id"]]


def test_bibtex_export_by_note_ids():
    from app.notes import bibtex

    out = _ingest("# 标题B\n\n导出测试内容。\n")
    bib = bibtex.export({"note_ids": [out["note_id"]]})
    assert bib.strip().startswith("@"), f"note_ids 导出应返回 BibTeX，实际 {bib!r}"


def test_list_notes_source_ids(client):
    out = _ingest("# 列表\n\n内容。\n")
    notes = client.get("/api/notes").json()["notes"]
    row = next(n for n in notes if n["id"] == out["note_id"])
    assert row["source_ids"] == [out["source_id"]]


def test_bibtex_refresh_no_unbounded_growth():
    from app.notes import bibtex

    out = _ingest("# 重复刷新\n\n正文。\n")
    sid = out["source_id"]
    bibtex.resolve(sid, refresh=True)
    bibtex.resolve(sid, refresh=True)
    n = db.one("SELECT COUNT(*) c FROM bibliography WHERE source_id=?", (sid,))["c"]
    assert n == 1, f"refresh 应 upsert 而不是无限插入，当前 {n} 行"


# ---------------- P1-7 lint ignored 保持 ----------------


def test_lint_ignored_status_persists():
    from app.agents import lint
    from app.notes import service

    out = _ingest("# 标题L\n\n正文。\n")
    nid = out["note_id"]
    md = service.read_note(nid) + "\n\n死锚点 `[[@src:src_nope#99]]`。\n"
    service.persist_note(nid, md, "user")
    lint.run()
    rows = db.q("SELECT id FROM lint_issues WHERE kind='dead-anchor' AND status='open'")
    assert rows, "应产生 dead-anchor open 问题"
    iid = rows[0]["id"]
    db.x("UPDATE lint_issues SET status='ignored' WHERE id=?", (iid,))
    lint.run()
    st = db.one("SELECT status FROM lint_issues WHERE id=?", (iid,))["status"]
    assert st == "ignored", f"ignored 被巡检重置为 {st}"


# ---------------- P1-8 分类环检测 ----------------


def test_category_merge_and_move_block_cycles(client):
    a = client.post("/api/categories", json={"name": "Alpha-cycle"}).json()["id"]
    b = client.post("/api/categories", json={"name": "Beta-cycle"}).json()["id"]
    # b 是 a 的子类
    assert client.post(f"/api/categories/{b}/move", json={"parent_id": a}).status_code == 200
    # 把 a 合并进自己的后代 b → 必须拒绝
    r = client.post(f"/api/categories/{a}/merge", json={"into": b})
    assert r.status_code == 400, r.text
    # 把 a 移到自己的后代 b 下 → 必须拒绝
    r = client.post(f"/api/categories/{a}/move", json={"parent_id": b})
    assert r.status_code == 400, r.text
    # 合法合并（b 并入 a）仍然允许
    r = client.post(f"/api/categories/{b}/merge", json={"into": a})
    assert r.status_code == 200, r.text


def test_category_move_without_from_cat_leaves_no_duplicate(client):
    """不带 from_cat 的移动（API 允许省略）不能留下跨分类重复行；
    随后的 merge 也不能因 UNIQUE(category_id, item_kind, item_id) 崩溃。"""
    from app.ingest import pipeline

    prepared = pipeline.prepare(b"# dup test\n\nbody.\n", "dup.md")
    out = pipeline.run_ingest(prepared["source_id"], prepared["parsed"])
    sid, nid = out["source_id"], out["note_id"]
    old = client.post("/api/categories", json={"name": "旧分类"}).json()["id"]
    new = client.post("/api/categories", json={"name": "新分类"}).json()["id"]
    # 入库时笔记可能已带自动分类行；用户移动时只给 to_cat（API 允许省 from_cat）
    assert client.post(
        "/api/categories/items/move", json={"item_kind": "note", "item_id": nid, "to_cat": old}
    ).status_code == 200
    # 笔记移动要同步文件 frontmatter category（文件是同步载体，编辑器下拉读它）
    from app.notes import sections, service

    meta, _ = sections.parse_frontmatter(service.read_note(nid))
    assert meta.get("category") == old, "笔记移动后 frontmatter category 应同步更新"
    assert client.post(
        "/api/categories/items/move", json={"item_kind": "note", "item_id": nid, "to_cat": new}
    ).status_code == 200
    from app.core import db

    rows = db.q(
        "SELECT category_id FROM category_items WHERE item_kind='note' AND item_id=?", (nid,)
    )
    assert len(rows) == 1 and rows[0]["category_id"] == new, "移动后只应剩目标分类一行"
    # 模拟历史重复行：旧分类里还残留一条 auto 行（旧版 move_item 的遗留）
    db.x(
        "INSERT INTO category_items(category_id, item_kind, item_id, score, origin) VALUES (?,?,?,?, 'auto')",
        (old, "note", nid, 0.5),
    )
    # merge 旧分类 → 新分类：不崩，且保留目标侧 user 行（源侧 auto 行被删）
    assert client.post(f"/api/categories/{old}/merge", json={"into": new}).status_code == 200
    rows = db.q(
        "SELECT category_id, origin FROM category_items WHERE item_kind='note' AND item_id=?", (nid,)
    )
    assert (
        len(rows) == 1 and rows[0]["category_id"] == new and rows[0]["origin"] == "user"
    ), "合并后应保留目标侧 user 归属"


# ---------------- P2-10 / P2-11 向量删除 ----------------


def test_reindex_source_keeps_segments():
    from app.ingest import pipeline

    out = _ingest("# T\n\n段一。\n\n段二。\n\n段三。\n")
    sid = out["source_id"]
    pipeline.reindex_source(sid)
    n = db.one("SELECT COUNT(*) c FROM segments WHERE source_id=?", (sid,))["c"]
    assert n >= 2


def test_delete_notes_without_table():
    import app.core.vectors as V

    V._store = None
    vs = V.get_vector_store()
    vs.delete_notes(["n_missing"])  # 表不存在时必须不抛异常


# ---------------- P2-12 fetch_all 失败可见性 ----------------


def test_fetch_all_records_source_failures(monkeypatch):
    from app.discovery import sources as rs

    def boom(name, categories, limit):
        raise RuntimeError("network down")

    monkeypatch.setattr(rs, "_fetch_one", boom)
    cfg.settings.radar_sources = ["arxiv", "openreview"]
    out = rs.fetch_all(["cs.CL"], 10)
    assert out == []
    assert len(rs.LAST_SOURCE_FAILURES) == 2
    assert any("radar-source-failed" in (r["action"] or "") for r in db.q("SELECT * FROM events"))


# ---------------- P2-13 cron 本地时区 ----------------


def test_scheduler_uses_local_timezone():
    import app.scheduler.jobs as jobs

    src = inspect.getsource(jobs.start)
    assert 'timezone="UTC"' not in src, "cron 应按本地时区解释，不应硬编码 UTC"


# ---------------- P2-14 解析失败不留无主 raw ----------------


def test_prepare_parse_failure_cleans_raw():
    from app.core import store
    from app.ingest import pipeline

    before = {str(p) for p in store.incoming_dir().rglob("*") if p.is_file()}
    with pytest.raises(Exception):  # noqa: B017  # 解析失败可能抛任意解析器异常
        pipeline.prepare(b"this is not a real pptx", "fake.pptx")
    after = {str(p) for p in store.incoming_dir().rglob("*") if p.is_file()}
    assert after - before == set(), f"解析失败留下无主暂存文件: {after - before}"


# ---------------- P2-16 gitnotes local ident ----------------


def test_gitnotes_ident_is_local():
    from app.sync import gitnotes

    d = gitnotes.init()
    assert gitnotes._git("config", "--local", "user.name", cwd=d).stdout.strip()
    assert "--local" in inspect.getsource(gitnotes._ensure_ident)


# ---------------- P2-17 LLM 重试 ----------------


def test_llm_retries_on_5xx(monkeypatch):
    from app.core import llm

    calls = {"n": 0}

    class _R:
        def __init__(self, code):
            self.status_code = code
            self._req = httpx.Request("POST", "http://x/chat")

        def raise_for_status(self):
            if self.status_code >= 400:
                raise httpx.HTTPStatusError(
                    "err", request=self._req, response=httpx.Response(self.status_code, request=self._req)
                )

        def json(self):
            return {"choices": [{"message": {"content": "ok", "tool_calls": None}}], "usage": {}}

    def fake_post(url, **kw):
        calls["n"] += 1
        return _R(500 if calls["n"] < 3 else 200)

    monkeypatch.setattr(llm.httpx, "post", fake_post)
    monkeypatch.setattr(llm.time, "sleep", lambda s: None)
    c = llm.LLM("http://127.0.0.1:9", "k", "real-model")
    res = c.chat([{"role": "user", "content": "hi"}])
    assert res.content == "ok"
    assert calls["n"] == 3, f"应重试两次后成功，实际调用 {calls['n']} 次"


# ---------------- P2-18 put_settings 严格校验 ----------------


def test_put_settings_strict(client):
    assert client.put("/api/admin/settings", json={"weekly_cron_extra": "0 0 * * *"}).status_code == 400
    assert client.put("/api/admin/settings", json={"is_primary": "no"}).status_code == 400
    assert client.put("/api/admin/settings", json={"digest_size": "notanint"}).status_code == 400
    r = client.put("/api/admin/settings", json={"digest_size": 9})
    assert r.status_code == 200, r.text


# ---------------- P2-19 auth token TTL ----------------


def test_auth_token_ttl(monkeypatch):
    import time as _t

    from app.core import auth

    monkeypatch.setattr(cfg.settings, "auth_password", "pw123")
    monkeypatch.setattr(cfg.settings, "auth_enabled", True)
    tok = auth.issue_token("pw123")
    assert auth.is_valid_token(tok)
    monkeypatch.setattr(auth, "_bucket_now", lambda: _t.time() // auth._BUCKET_SECS + 2)
    assert not auth.is_valid_token(tok), "token 超过 TTL 后应失效"
    assert auth.is_valid_token(auth.issue_token("pw123"))


# ---------------- P2 tasks：重启清扫 + 研究长任务池 ----------------


def test_tasks_sweep_stale_jobs():
    from app.core import tasks

    db.x(
        "INSERT INTO jobs(id, kind, agent, status, progress, log, created_at) VALUES ('j_stale','ingest','','running',0.5,'',?)",
        (db.utcnow(),),
    )
    n = tasks.sweep_stale_jobs()
    assert n >= 1
    row = db.one("SELECT * FROM jobs WHERE id='j_stale'")
    assert row["status"] == "failed" and "restart" in (row["log"] or "").lower()


def test_research_runs_on_long_pool():
    from app.core import tasks

    got = {}

    def fn(job_id=""):
        got["t"] = threading.current_thread().name

    jid = tasks.submit("research", fn)
    for _ in range(200):
        if tasks.get_job(jid)["status"] in ("done", "failed"):
            break
        time.sleep(0.05)
    assert tasks.get_job(jid)["status"] == "done"
    assert got["t"].startswith("kblong"), f"research 应在独立长任务池运行，实际线程 {got['t']}"


# ---------------- P4-3 rebuild 从 sidecar 重建 sources ----------------


def test_rebuild_restores_sources_from_sidecar():
    out = _ingest("# 重建\n\n正文。\n")
    sid = out["source_id"]
    sc_dir = Path(cfg.settings.data_dir) / "state" / "sources"
    files = list(sc_dir.glob("*.json")) if sc_dir.exists() else []
    assert any(json.loads(p.read_text(encoding="utf-8")).get("id") == sid for p in files), "入库后应写 sidecar"
    # 模拟从机：DB 清空（raw / notes / state 仍在）
    db.x("DELETE FROM source_files")
    db.x("DELETE FROM segments")
    db.x("DELETE FROM sources")
    from app.sync import rebuild

    res = rebuild.rebuild_all()
    row = db.one("SELECT id, title FROM sources WHERE id=?", (sid,))
    assert row is not None and row["title"], "rebuild 应从 sidecar 恢复 sources 表"
    assert res.get("sources_restored", 0) >= 1


# ---------------- P1-6 compose 默认开启认证 ----------------


def test_compose_defaults_auth_on():
    import re

    txt = (Path(__file__).parent.parent / "docker-compose.yml").read_text(encoding="utf-8")
    m = re.search(r"KB_AUTH_ENABLED:\s*\"\$\{KB_AUTH_ENABLED:-(\w+)\}", txt)
    assert m and m.group(1) == "true", "compose 绑定 0.0.0.0，认证默认必须为 true"


# ---------------- P3 杂项 ----------------


def test_legacy_ppt_rejected_with_hint():
    from app.ingest import pipeline

    with pytest.raises(Exception) as ei:
        pipeline.prepare(b"old ppt bytes", "slides.ppt")
    msg = str(ei.value).lower()
    assert "pptx" in msg or "转换" in msg, f"应给出转换提示，实际: {msg}"


def test_dead_code_removed():
    from app.ingest.parsers import pdf

    assert not hasattr(pdf, "export_page_image")
    import app.sync.gitnotes as gn

    assert "rel" not in inspect.signature(gn.last_commit_hash).parameters


def test_lint_contradiction_samples_all_sources(monkeypatch):
    """多来源时矛盾检测采样应覆盖每个来源，而非只取前 60 段。"""
    import app.core.llm as L
    from app.agents import lint

    sids = []
    for i in range(4):
        body = "\n\n".join(f"来源{i}第{j}段：用于采样测试的填充文本。" for j in range(20))
        out = _ingest(f"# 采样源{i}\n\n{body}\n")
        sids.append(out["source_id"])
    assert len({db.one("SELECT id FROM segments WHERE source_id=? ORDER BY seq", (s,))["id"] for s in sids}) == 4

    captured = {}

    class _Fake:
        def chat(self, msgs, **kw):
            captured["u"] = msgs[-1]["content"]
            return L.LLMResult(content='{"contradictions": []}')

    monkeypatch.setattr(L, "get_cheap", lambda: _Fake())
    lint._llm_contradictions()
    for sid in sids:
        assert sid in captured.get("u", ""), f"来源 {sid} 未进入矛盾检测采样"


# ---------------- P4-1 补实现：segment 纠错 + 原件内联 ----------------


def test_segment_edit_endpoint(client):
    out = _ingest("# 片段编辑\n\n原始段落一。\n\n原始段落二。\n")
    sid = out["source_id"]
    r = client.put(f"/api/sources/{sid}/segments/0", json={"text": "修改后的段落。"})
    assert r.status_code == 200, r.text
    segs = client.get(f"/api/sources/{sid}/segments").json()["segments"]
    assert segs[0]["text"] == "修改后的段落。"
    assert client.put(f"/api/sources/{sid}/segments/99", json={"text": "x"}).status_code == 404


def test_file_inline_no_attachment(client):
    out = _ingest("# 内联\n\n正文。\n")
    r = client.get(f"/api/sources/{out['source_id']}/file?inline=1")
    assert r.status_code == 200
    assert "attachment" not in (r.headers.get("content-disposition") or ""), "inline 模式不应触发下载"
