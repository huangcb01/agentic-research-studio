"""每日雷达：Atom 解析 + 打分/画像/反馈闭环 + 论文多轮问答（离线，注入论文）。"""

from __future__ import annotations

import pytest

from app.core import db, util
from app.discovery import digest
from app.discovery.sources import arxiv
from app.ingest import pipeline

SAMPLE_ATOM = """<?xml version="1.0"?>
<feed xmlns="http://www.w3.org/2005/Atom" xmlns:arxiv="http://arxiv.org/schemas/atom">
<entry><id>http://arxiv.org/abs/2401.12345v2</id><title>Test Paper Title</title>
<summary>An abstract about large language model alignment.</summary>
<author><name>Alice B.</name></author><published>2024-01-01T00:00:00Z</published>
<arxiv:primary_category term="cs.CL"/></entry>
</feed>"""


def test_parse_atom():
    ps = arxiv.parse_atom(SAMPLE_ATOM)
    assert len(ps) == 1
    assert ps[0]["external_id"] == "2401.12345"
    assert ps[0]["title"] == "Test Paper Title"
    assert ps[0]["pdf_url"] == "https://arxiv.org/pdf/2401.12345"


def test_arxiv_429_uses_backoff_and_retries(monkeypatch):
    calls = []
    sleeps = []

    class Response:
        def __init__(self, status):
            self.status_code = status
            self.headers = {}
            self.text = SAMPLE_ATOM

        def raise_for_status(self):
            if self.status_code >= 400:
                raise RuntimeError(f"HTTP {self.status_code}")

    responses = iter([Response(429), Response(429), Response(200)])

    def fake_get(url, **kwargs):
        calls.append((url, kwargs))
        return next(responses)

    monkeypatch.setattr(arxiv.httpx, "get", fake_get)
    monkeypatch.setattr(arxiv.time, "sleep", lambda seconds: sleeps.append(seconds))
    monkeypatch.setattr(arxiv.time, "monotonic", lambda: 0.0)
    monkeypatch.setattr(arxiv.random, "uniform", lambda _a, _b: 0.0)
    monkeypatch.setattr("app.config.settings.arxiv_min_interval", 0.0)
    monkeypatch.setattr("app.config.settings.arxiv_retry_attempts", 3)
    monkeypatch.setattr("app.config.settings.arxiv_retry_max_delay", 300.0)

    r = arxiv._request("https://export.arxiv.org/api/query?x=1")
    assert r.status_code == 200
    assert len(calls) == 3
    assert sleeps == [30.0, 60.0]


def test_arxiv_request_passes_explicit_proxy(monkeypatch):
    seen = {}

    class Response:
        status_code = 200
        text = SAMPLE_ATOM

        def __init__(self):
            self.headers = {}

        def raise_for_status(self):
            pass

    def fake_get(url, **kwargs):
        seen.update(kwargs)
        return Response()

    monkeypatch.setattr(arxiv.httpx, "get", fake_get)
    monkeypatch.setattr(arxiv.time, "monotonic", lambda: 0.0)
    monkeypatch.setattr("app.config.settings.arxiv_min_interval", 0.0)
    monkeypatch.setattr("app.config.settings.arxiv_proxy", "http://127.0.0.1:7897")

    arxiv.fetch_by_id("2401.12345")
    assert seen["proxy"] == "http://127.0.0.1:7897"
    assert seen["trust_env"] is False


def test_digest_run_and_feedback():
    # 造兴趣画像：先入一篇 LLM 对齐相关笔记
    res = pipeline.prepare(b"# LLM\n\nlarge language model alignment reward.\n", "seed.md")
    pipeline.run_ingest(res["source_id"], res["parsed"])

    papers = [
        {"external_id": "2401.11111", "title": "Large Language Model Alignment", "authors": "A",
         "abstract": "Reinforcement learning for large language model alignment via reward.",
         "url": "u", "pdf_url": "p", "published": "2024-01-01", "venue": "arXiv"},
        {"external_id": "2401.22222", "title": "Cooking Recipes", "authors": "B",
         "abstract": "How to bake bread at home.", "url": "u2", "pdf_url": "p2",
         "published": "2024-01-02", "venue": "arXiv"},
    ]
    out = digest.run(papers=papers)
    assert out["count"] >= 1
    latest = digest.latest()
    assert latest["run"] and latest["items"]
    # 相关性排序：LLM 对齐应排在烘焙前面
    titles = [it["title"] for it in latest["items"]]
    assert titles.index("Large Language Model Alignment") < titles.index("Cooking Recipes")
    rec = latest["items"][0]
    digest.feedback(rec["id"], "read")
    assert db.one("SELECT status FROM recommendations WHERE id=?", (rec["id"],))["status"] == "read"


def test_profile_blacklist_from_feedback():
    res = pipeline.prepare(b"# X\n\nsome quantum text\n", "x.md")
    pipeline.run_ingest(res["source_id"], res["parsed"])
    papers = [{"external_id": "e1", "title": "Quantum thing", "authors": "a",
               "abstract": "quantum stuff", "url": "u", "pdf_url": "p", "published": "2024", "venue": "arXiv"}]
    digest.run(papers=papers)
    rec = digest.latest()["items"][0]
    digest.feedback(rec["id"], "blacklisted", terms=["quantum"])
    from app.discovery import profile

    assert "quantum" in profile.get()["blacklist"]


def test_profile_absorbs_noted_recommendations():
    from app.discovery import profile

    papers = [
        {"external_id": "2401.33333", "title": "Gaussian Splatting Rendering", "authors": "A",
         "abstract": "gaussian splatting for real-time rendering.", "url": "u", "pdf_url": "p",
         "published": "2024-01-01", "venue": "arXiv"},
    ]
    digest.run(papers=papers)
    rec = digest.latest()["items"][0]

    # 未反馈前，该论文的关键词不进画像
    assert "splatting" not in profile.get()["keywords"]

    # 「记住」后进入长窗关键词（雷达打分会因此加权同类论文）
    digest.feedback(rec["id"], "noted")
    assert "splatting" in profile.get()["keywords"]


def test_noted_title_deduped_against_sources():
    """已入库来源与「记住」的推荐同名时，长窗权重只计一次（不双重加权）。"""
    from app.core import util
    from app.discovery import profile

    db.x("INSERT INTO sources(id, type, title, status, created_at) VALUES (?,?,?,?,?)",
         ("src_a", "paper", "Alpha Beta One", "ready", util.utcnow()))
    db.x("INSERT INTO sources(id, type, title, status, created_at) VALUES (?,?,?,?,?)",
         ("src_t", "paper", "Target Paper Alpha", "ready", util.utcnow()))
    papers = [
        {"external_id": "2401.44444", "title": "Target Paper Alpha", "authors": "A",
         "abstract": "target paper alpha.", "url": "u", "pdf_url": "p",
         "published": "2024-01-01", "venue": "arXiv"},
    ]
    digest.run(papers=papers)
    rec = digest.latest()["items"][0]
    digest.feedback(rec["id"], "noted")

    kws = profile.get()["keywords"]
    # 去重后 target 频次=1（与 beta/one 并列），若双重加权则 target=2 会排到它们前面
    assert kws.index("one") < kws.index("target")


def test_latest_marks_ingested_state():
    """已入库来源应让 latest() 标 ingested（前端据此把按钮置为已入库/禁用）。"""
    papers = [
        {"external_id": "2401.77777", "title": "Ingested Paper", "authors": "A",
         "abstract": "some abstract.", "url": "u", "pdf_url": "p",
         "published": "2024-01-01", "venue": "arXiv"},
    ]
    digest.run(papers=papers)
    assert digest.latest()["items"][0]["ingested"] == ""

    db.x("INSERT INTO sources(id, type, title, external_id, status, created_at) VALUES (?,?,?,?,?,?)",
         ("src_ing", "paper", "Ingested Paper", "2401.77777", "ready", util.utcnow()))
    assert digest.latest()["items"][0]["ingested"] == "ready"


def test_ask_paper_multi_turn():
    papers = [
        {"external_id": "2401.55555", "title": "Curriculum Distillation Networks", "authors": "A",
         "abstract": "We propose curriculum distillation for small models.", "url": "u", "pdf_url": "p",
         "published": "2024-01-01", "venue": "arXiv"},
    ]
    digest.run(papers=papers)
    rec = digest.latest()["items"][0]

    r1 = digest.ask_paper(rec["id"], "这篇论文研究什么？")
    assert r1["session_id"]
    assert "mock 论文问答" in r1["answer"]
    assert "Curriculum Distillation" in r1["answer"]

    # 第二轮：同一会话线程，历史落库且参与上下文
    r2 = digest.ask_paper(rec["id"], "它的方法是什么？")
    assert r2["session_id"] == r1["session_id"]
    assert "第2轮" in r2["answer"]

    sess = digest.paper_qa_session(rec["id"])
    assert sess["session_id"] == r1["session_id"]
    assert [m["role"] for m in sess["messages"]] == ["user", "assistant", "user", "assistant"]

    # 错误路径
    with pytest.raises(ValueError):
        digest.ask_paper("rec_nope", "hi")
    with pytest.raises(ValueError):
        digest.ask_paper(rec["id"], "   ")
    with pytest.raises(ValueError):
        digest.ask_paper(rec["id"], "hi", session_id="pqa_wrong")
