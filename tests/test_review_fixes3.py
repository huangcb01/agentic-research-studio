"""独立审查第三轮（2026-10-02）修复回归测试（全离线：mock LLM + hash 嵌入）。

BUG 类测试在修复前必须失败（RED），guard 类测试在修复前后都应通过。
判定记录见 docs/bug-20261002-review-fixes3.md。
"""

from __future__ import annotations

import inspect
import json
import re
import time
import tomllib
from pathlib import Path

import httpx
import pytest

from app.core import db

ROOT = Path(__file__).resolve().parent.parent


def _ingest(data: bytes, name: str = "doc.md", **kw) -> dict:
    from app.ingest import pipeline

    if isinstance(data, str):
        data = data.encode()
    res = pipeline.prepare(data, name, **kw)
    assert "duplicate_of" not in res, res
    return pipeline.run_ingest(res["source_id"], res["parsed"])


class _R:
    """httpx.Response 最小替身。"""

    def __init__(self, status, headers=None, content=b""):
        self.status_code = status
        self.headers = headers or {}
        self.content = content
        self.url = ""

    def raise_for_status(self):
        if self.status_code >= 400:
            req = httpx.Request("GET", "http://x")
            raise httpx.HTTPStatusError("s", request=req, response=httpx.Response(self.status_code, request=req))


# ---------------- P0-1 / P3-18 docker-compose ----------------


def test_compose_valid_yaml():
    """compose 必须是合法 YAML（第二轮 #6 改动引入了缩进错误，docker compose up 必炸）。"""
    import yaml

    data = yaml.safe_load((ROOT / "docker-compose.yml").read_text(encoding="utf-8"))
    assert "kb" in data["services"]


def test_compose_no_dead_bind_port():
    """KB_BIND_PORT 是死配置（Settings 无此字段，CMD 硬编码 8000）。"""
    import yaml

    env = yaml.safe_load((ROOT / "docker-compose.yml").read_text(encoding="utf-8"))["services"]["kb"]["environment"]
    assert "KB_BIND_PORT" not in env


# ---------------- P1-2 QA 范围键名 ----------------


def test_frontend_scope_sends_backend_keys():
    """前端 scope 键必须是后端认识的 note_ids/source_ids（不再是 notes/srcs）。"""
    js = (ROOT / "web" / "app-views-extra.js").read_text(encoding="utf-8")
    assert "note_ids" in js and "source_ids" in js
    assert '[k + "s"]' not in js, "前端仍在拼旧键名（notes/srcs），后端解析为 None = 全库"


def test_scope_backend_contract():
    """guard：后端对 note_ids/source_ids 的解析与过滤行为。"""
    from app.qa import retrieval

    a = _ingest("# 范围甲\n\nALPHA-UNIQ-1 甲内容。\n")
    b = _ingest("# 范围乙\n\nBETA-UNIQ-2 乙内容。\n")
    sids = retrieval.scope_source_ids({"note_ids": [a["note_id"]]})
    assert a["source_id"] in sids and b["source_id"] not in sids
    r = retrieval.search("内容", k=10, scope={"source_ids": [a["source_id"]]})
    assert r and all(h["source_id"] == a["source_id"] for h in r)


def test_qa_scope_end_to_end():
    """guard：经完整 QA agent 工具循环，范围外的来源不得被引用。"""
    from app.qa import agent

    a = _ingest("# 范围源\n\nALPHA-UNIQ-3 甲内容。\n")
    _ingest("# 范围外\n\nBETA-UNIQ-3 乙内容。\n")
    out = agent.ask("内容", {"source_ids": [a["source_id"]]}, max_turns=4)
    cits = out.get("citations") or []
    assert cits, "QA 应产生引用"
    assert all(c["source_id"] == a["source_id"] for c in cits), "范围外的来源被引用了"


# ---------------- P1-3 SSRF 重定向护栏下沉 netguard ----------------


def test_netguard_fetch_public_redirect_to_private(monkeypatch):
    import app.core.netguard as ng

    calls: list[str] = []

    def fake_get(url, **kw):
        calls.append(url)
        assert not kw.get("follow_redirects"), "必须逐跳手动校验，不能用 follow_redirects"
        if url.startswith("http://93.184.216.34"):
            return _R(302, {"location": "http://127.0.0.1:9999/steal"})
        raise AssertionError(f"directly fetched non-public URL: {url}")

    monkeypatch.setattr(httpx, "get", fake_get)
    with pytest.raises(ValueError):
        ng.fetch_public("http://93.184.216.34/x.pdf")
    assert not any("127.0.0.1" in c for c in calls)


def test_netguard_fetch_public_follows_public_redirect(monkeypatch):
    import app.core.netguard as ng

    def fake_get(url, **kw):
        if url.startswith("http://93.184.216.34"):
            return _R(302, {"location": "http://198.51.100.7/next"})
        if url.startswith("http://198.51.100.7"):
            return _R(200, {"content-type": "application/pdf"}, b"OK")
        raise AssertionError(url)

    monkeypatch.setattr(httpx, "get", fake_get)
    r = ng.fetch_public("http://93.184.216.34/a")
    assert r.content == b"OK"


def test_research_pdf_redirect_blocked(monkeypatch):
    """research 下载 pdf_url 也须逐跳校验（与 add_url 同一深度）。"""
    import app.agents.research as R

    calls: list[str] = []

    def fake_get(url, **kw):
        calls.append(url)
        if url.startswith("http://93.184.216.34"):
            if kw.get("follow_redirects"):
                calls.append("http://127.0.0.1:9999/steal")
                return _R(200, {"content-type": "application/pdf"}, b"SECRET")
            return _R(302, {"location": "http://127.0.0.1:9999/steal"})
        raise AssertionError(f"directly fetched non-public URL: {url}")

    monkeypatch.setattr(httpx, "get", fake_get)
    papers = [{"external_id": "s2:r3", "title": "t", "authors": "", "abstract": "",
               "url": "https://x/p", "pdf_url": "http://93.184.216.34/p.pdf"}]
    new = R._ingest_papers(papers)
    assert new == []
    assert not any("127.0.0.1" in c for c in calls), f"跟随重定向落到内网: {calls}"
    assert db.q("SELECT action FROM events WHERE action='research-ingest-fail'")


# ---------------- P1-4 openreview categories ----------------


def test_openreview_uses_categories_and_logs(monkeypatch, caplog):
    import app.discovery.sources.openreview as orv

    seen: dict = {}

    def fake_get(url, **kw):
        seen.update(kw.get("params") or {})
        return _R(200, {"content-type": "application/json"}, json.dumps({"notes": []}).encode())

    monkeypatch.setattr(orv.httpx, "get", fake_get)
    assert orv.fetch(["cs.CL", "cs.AI"], limit=5) == []
    assert "cs.CL" in (seen.get("query") or ""), "categories 未传入 OpenReview 查询"

    def boom(url, **kw):
        raise RuntimeError("offline")

    monkeypatch.setattr(orv.httpx, "get", boom)
    with caplog.at_level("WARNING"):
        orv.fetch(["cs.CL"])
    assert any("openreview" in rec.message.lower() for rec in caplog.records), "抓取失败必须留日志"


# ---------------- P2-5 edit_segment 重嵌入失败留痕 ----------------


def test_edit_segment_reembed_failure_logged(client, monkeypatch, caplog):
    import app.core.vectors as V

    out = _ingest("# 日志核查\n\n原段落内容。\n")

    class _BoomEmbedder:
        dim = 512

        def embed(self, texts):
            raise RuntimeError("embed down")

    monkeypatch.setattr(V, "get_embedder", lambda: _BoomEmbedder())
    with caplog.at_level("WARNING"):
        r = client.put(f"/api/sources/{out['source_id']}/segments/0", json={"text": "修改后的段落"})
    assert r.status_code == 200, "片段文本更新本身应成功"
    assert any(rec.levelno >= 30 for rec in caplog.records), "重嵌入失败不能静默（向量会停留在旧值）"


# ---------------- P2-6 / P2-7 / P3-28 向量层 ----------------


def test_vector_store_mutation_locked():
    """LanceDB 单连接被多池并发共享，写操作必须加进程锁。"""
    from app.core import vectors

    src = inspect.getsource(vectors.VectorStore)
    assert "self._lock" in src and "with self._lock" in src, "VectorStore 写路径缺少互斥锁"


def test_vector_search_dim_mismatch_degrades(caplog):
    """查询向量与表维度不符（主嵌入故障 fallback 场景）→ 降级空结果 + 日志，而不是抛错。"""
    import app.core.vectors as V

    vs = V.get_vector_store()
    dim = V.get_embedder().dim
    vs.upsert_segments([{"id": "seg_dimx", "vector": [0.01] * dim, "source_id": "src_dimx", "seq": 1}])
    with caplog.at_level("WARNING"):
        out = vs.search_segments([0.01] * (dim * 2), k=5)
    assert out == []
    assert any(rec.levelno >= 30 for rec in caplog.records), "维度错配必须留降级日志（否则与'召回差'不可区分）"


def test_vector_search_metric_explicit_cosine():
    """距离度量显式 cosine + 阈值注释语义一致（LanceDB 默认度量不能靠隐式假设）。"""
    from app.core import vectors
    from app.ingest import dedup

    src = inspect.getsource(vectors.VectorStore)
    assert '.metric("cosine")' in src, "向量检索必须显式指定 cosine 度量"
    assert "cosine" in inspect.getsource(dedup), "dedup 阈值注释必须与实际度量一致"


# ---------------- P2-8 版本跟踪限速与失败计数 ----------------


def test_versiontrack_spacing_and_failure_count(monkeypatch):
    from app.discovery import versiontrack as vt
    from app.discovery.sources import arxiv as ax

    for i, aid in enumerate(("2401.90001", "2401.90002")):
        db.x(
            "INSERT INTO sources(id,type,title,authors,external_id,dedup_key,url,status,meta,created_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?)",
            (f"src_vt{i}", "paper", "v", "a", aid, f"vt-{i}", "u", "ready", "{}", db.utcnow()),
        )
    sleeps: list[float] = []
    monkeypatch.setattr(time, "sleep", lambda s: sleeps.append(s))

    def fake_info(aid):
        if aid == "2401.90001":
            raise RuntimeError("rate limited")
        return {"external_id": aid, "latest_version": 1, "published": "", "title": "v"}

    monkeypatch.setattr(ax, "version_info", fake_info)
    out = vt.check_all()
    assert len(sleeps) >= 1 and min(sleeps) >= 2, "逐篇请求必须有间隔（arXiv 要求 ~3s）"
    assert out.get("failed") == 1, "失败数必须可见，否则限流时'版本跟踪'静默半瘫"


# ---------------- P2-9 LLM 重复检测被误标已修复 ----------------


def test_llm_duplicate_independent_kind(monkeypatch):
    import app.core.llm as L
    from app.agents import lint

    _ingest("# 重复甲\n\n重复甲第一段。\n\n重复甲第二段。\n")
    _ingest("# 重复乙\n\n重复乙第一段。\n")
    ids = [r["id"] for r in db.q("SELECT id FROM segments ORDER BY rowid LIMIT 2")]
    assert len(ids) == 2

    class _FakeLLM:
        def chat(self, *a, **kw):
            return L.LLMResult(content=json.dumps(
                {"contradictions": [], "duplicates": [{"a": ids[0], "b": ids[1]}]}))

    monkeypatch.setattr(L, "get_cheap", lambda: _FakeLLM())
    fresh = lint._llm_contradictions()
    assert fresh, "LLM 的重复发现应入库"
    kinds = {i["kind"] for i in fresh}
    assert "duplicate" not in kinds, "LLM 发现不能用确定性检查的 kind（会被其对账误标 fixed）"
    assert "dup-suspect" in kinds

    # 模拟下一轮体检：确定性对账 + LLM 对账都跑一遍，suspect 应保持 open
    llm_fresh = lint._llm_contradictions()
    lint._reconcile("duplicate", lint.check_duplicates())
    lint._reconcile("dup-suspect", [i for i in llm_fresh if i["kind"] == "dup-suspect"])
    row = db.one("SELECT status FROM lint_issues WHERE kind='dup-suspect' AND target_id=?", (ids[0],))
    assert row and row["status"] == "open", "LLM 疑似重复不应被确定性对账标成已修复"


def test_frontend_lint_kind_label():
    js = (ROOT / "web" / "app-views-extra.js").read_text(encoding="utf-8")
    assert "dup-suspect" in js, "前端 lint 视图需为 dup-suspect 提供中文标签"


# ---------------- P2-10 cron 保存即生效 ----------------


def test_settings_cron_change_reschedules(client):
    import app.scheduler.jobs as J

    assert J._s is not None
    r = client.put("/api/admin/settings", json={"radar_cron": "0 3 * * *"})
    assert r.status_code == 200
    j = J._s.get_job("radar")
    assert int(j.trigger.hour) == 3, "改 cron 后调度器未重排（旧表达式仍生效，需重启）"


# ---------------- P2-11 recluster 后台化 ----------------


def test_recluster_runs_as_background_job(client):
    _ingest("# 重聚类\n\n内容。\n")
    r = client.post("/api/categories/recluster")
    assert r.status_code == 200
    assert "job_id" in r.json(), "recluster（全库 embed + N 次 LLM 命名）是长任务，必须走后台 job"


# ---------------- P2-12 入库失败可重跑 ----------------


def test_ingest_failure_marks_source_failed(monkeypatch):
    """笔记生成失败时来源必须标 failed（不再永久卡 parsing）。"""
    import app.notes.generator as gen
    from app.ingest import pipeline

    def boom(*a, **kw):
        raise RuntimeError("llm down")

    monkeypatch.setattr(gen, "generate_note_md", boom)
    res = pipeline.prepare("# 会失败\n\n正文。\n".encode(), "f.md", "text")
    with pytest.raises(RuntimeError):
        pipeline.run_ingest(res["source_id"], res["parsed"])
    st = db.one("SELECT status FROM sources WHERE id=?", (res["source_id"],))["status"]
    assert st == "failed", f"失败来源应标 failed，当前 {st}（永久卡 parsing）"


def test_retry_endpoint_reingests(client):
    from app.ingest import pipeline

    res = pipeline.prepare("# 可重跑\n\n正文。\n".encode(), "r.md", "text")
    pipeline.run_ingest(res["source_id"], res["parsed"])
    sid = res["source_id"]
    db.x("UPDATE sources SET status='failed' WHERE id=?", (sid,))

    def note_count() -> int:
        return db.one(
            "SELECT COUNT(*) c FROM notes n, json_each(COALESCE(NULLIF(n.source_ids,''),'[]')) je WHERE je.value=?",
            (sid,),
        )["c"]

    n_before = note_count()
    r = client.post(f"/api/sources/{sid}/retry")
    assert r.status_code == 200, r.text
    assert "job_id" in r.json()
    st = ""
    for _ in range(150):  # 全量并行跑时任务池（4 槽）可能被其他测试的 job 占满，放宽到 30s
        st = db.one("SELECT status FROM sources WHERE id=?", (sid,))["status"]
        if st == "ready":
            break
        time.sleep(0.2)
    assert st == "ready", f"重试后来源应回到 ready，实际 {st}"
    assert note_count() == n_before, "重试应复用既有笔记，不应再建一篇"
    # 未知来源 404
    assert client.post("/api/sources/src_nosuch/retry").status_code == 404


def test_add_arxiv_auto_retries_failed_source(client):
    """对已入库失败（failed）的论文再点「入库」→ 自动转重试，而不是报重复。"""
    from app.ingest import pipeline

    res = pipeline.prepare("# 自动重试\n\n正文。\n".encode(), "ar.md", "text", external_id="2401.99901")
    pipeline.run_ingest(res["source_id"], res["parsed"])
    sid = res["source_id"]
    db.x("UPDATE sources SET status='failed' WHERE id=?", (sid,))

    r = client.post("/api/sources/arxiv", json={"arxiv_id": "2401.99901"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body.get("retried") is True
    assert body["source_id"] == sid
    assert body.get("job_id")


# ---------------- P2-13 pgrep 跨平台 ----------------


def test_syncthing_status_no_pgrep():
    """pgrep 在 Windows 不存在；运行探测应跨平台（如探活 8384 端口）。"""
    from app.api import admin

    src = inspect.getsource(admin.syncthing_status)
    assert "pgrep" not in src


# ---------------- P3-14 裸 except:pass 清零 ----------------


def test_no_bare_except_pass_in_app():
    bad = []
    for p in (ROOT / "app").rglob("*.py"):
        src = p.read_text(encoding="utf-8")
        if re.search(r"except Exception:\s*\n\s*pass\s*\n", src):
            bad.append(str(p.relative_to(ROOT)))
    assert not bad, f"仍有裸 except:pass（静默吞错）: {bad}"


# ---------------- P3-15 / P3-16 bibtex ----------------


def test_bibtex_key_cjk_author_unique():
    from app.notes import bibtex

    k1 = bibtex._key({"author": "张三; 李四", "title": "深度学习导论", "year": "2024"})
    k2 = bibtex._key({"author": "王五", "title": "强化学习入门", "year": "2024"})
    assert k1 != "ref2024" and k2 != "ref2024", "中文作者不能全塌缩成 refYYYY"
    assert k1 != k2, "同一年多篇中文作者论文 key 冲突"


def test_bibtex_key_batch_dedup():
    from app.notes import bibtex

    f = {"author": "张三", "title": "同一篇", "year": "2024", "external_id": ""}
    used: set = set()
    b1 = bibtex.to_bibtex(f, {"type": "paper", "external_id": ""}, used)
    b2 = bibtex.to_bibtex(f, {"type": "paper", "external_id": ""}, used)
    assert b1.splitlines()[0] != b2.splitlines()[0], "同批导出 key 必须唯一"


def test_bibtex_eprint_only_for_arxiv():
    from app.notes import bibtex

    out = bibtex.to_bibtex(
        {"title": "T", "author": "A", "year": "2024", "external_id": "9787111223344"},
        {"type": "textbook", "external_id": "9787111223344"})
    assert "eprint" not in out and "archivePrefix" not in out, "ISBN 不能写成 arXiv eprint"
    out2 = bibtex.to_bibtex(
        {"title": "T2", "author": "B", "year": "2024", "external_id": "2401.00001"},
        {"type": "paper", "external_id": "2401.00001"})
    assert "eprint" in out2 and "archivePrefix" in out2


# ---------------- P3-17 / P3-19 依赖与 scheme ----------------


def test_no_dead_arxiv_dep_and_dev_extra():
    pp = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert not any(d.strip().lower().startswith("arxiv") for d in pp["project"]["dependencies"]), \
        "PyPI arxiv 包是死依赖（代码全部 httpx 直连 export API）"
    df = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    assert "--extra dev" not in df, "ruff/mypy/pytest 不应进生产镜像"


def test_arxiv_source_uses_https():
    from app.discovery.sources import arxiv

    src = inspect.getsource(arxiv)
    assert "http://export.arxiv.org" not in src, "同一 host 不应混用 http/https"


# ---------------- P3-20 ~ P3-23 前端 ----------------


def test_frontend_statusbar_includes_queued():
    js = (ROOT / "web" / "app-core.js").read_text(encoding="utf-8")
    assert '"queued"' in js, "job 刚提交时状态是 queued，状态条漏掉它"


def test_frontend_resolve_toast_uses_length():
    js = (ROOT / "web" / "app-views-extra.js").read_text(encoding="utf-8")
    assert "r.resolved.length" in js, "resolved 是数组，直接插模板会显示 [object Object]"


def test_frontend_sse_parse_guarded():
    js = (ROOT / "web" / "app-views-extra.js").read_text(encoding="utf-8")
    idx = js.index("cb.onStep(JSON.parse")
    seg = js[max(0, idx - 250): idx + 250]
    assert "try" in seg and "catch" in seg, "SSE 流式帧 JSON.parse 未容错，坏帧会中断整个问答流"


def test_frontend_editor_beforeunload_guard():
    js = (ROOT / "web" / "app-views-main.js").read_text(encoding="utf-8")
    assert "beforeunload" in js, "编辑器有未保存标记但离开页面无确认，切走即丢"


def test_frontend_note_citations_anchor_user_sections():
    core = (ROOT / "web" / "app-core.js").read_text(encoding="utf-8")
    main = (ROOT / "web" / "app-views-main.js").read_text(encoding="utf-8")
    assert "class=\"ublock\"" in core and "sectionIds[blockIndex++]" in core
    assert "d.sections || []).map((s) => s.id)" in main


# ---------------- P3-24 gitignore 冲突残留 ----------------


def test_notes_gitignore_excludes_conflict_files():
    from app.sync import gitnotes

    d = gitnotes.init()
    gi = (d / ".gitignore").read_text(encoding="utf-8")
    assert "*.conflict-*" in gi, "Syncthing 冲突残留不应被 git add -A 提交进历史"


def test_gitignore_backfilled_for_existing_repo():
    from app.sync import gitnotes

    d = gitnotes.repo_dir()
    d.mkdir(parents=True, exist_ok=True)
    (d / ".gitignore").write_text("resolving.lock\n*.tmp\n", encoding="utf-8")
    gitnotes.init()
    assert "*.conflict-*" in (d / ".gitignore").read_text(encoding="utf-8"), "已存在的 .gitignore 也要补"


# ---------------- P3-25 md locator 键名 ----------------


def test_md_locator_uses_para_not_line():
    from app.ingest import pipeline

    res = pipeline.prepare("# L\n\n第一段。\n\n第二段。\n".encode(), "m.md", "text")
    locs = [s.locator for s in res["parsed"].segments]
    assert all("line" not in loc for loc in locs), "段落序号不能叫 line（UI 会显示成行号）"
    assert any("para" in loc for loc in locs)


# ---------------- P3-26 bool 不能冒充 int ----------------


def test_put_settings_rejects_bool_for_int(client):
    r = client.put("/api/admin/settings", json={"digest_size": True})
    assert r.status_code == 400, "JSON true 是 int 子类，isinstance 会放行"


# ---------------- P3-27 replace_auto 只动首个块 ----------------


def test_replace_auto_touches_only_first_block():
    from app.notes import sections

    md = ("<!-- auto:begin:overview -->\n真身\n<!-- auto:end:overview -->\n\n"
          "用户粘贴的示例：\n<!-- auto:begin:overview -->\n假身\n<!-- auto:end:overview -->\n")
    out = sections.replace_auto(md, "overview", "NEW")
    assert out.count("NEW") == 1, "auto 标记被粘贴进正文时，替换只能作用于真身块"
    assert "假身" in out, "用户粘贴的同款块被 AI 覆盖了"


# ---------------- P3-29 文件尾换行 ----------------


def test_review_fixes2_trailing_newline():
    p = Path(__file__).with_name("test_review_fixes2.py")
    assert p.read_text(encoding="utf-8").endswith("\n")


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(pytest.main([__file__, "-v"]))
