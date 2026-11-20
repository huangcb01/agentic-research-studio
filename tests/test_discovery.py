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


def test_feedback_does_not_rebuild_profile_synchronously(monkeypatch):
    paper = {"external_id": "2401.feedback", "title": "Feedback Paper", "authors": "A",
             "abstract": "a paper about feedback", "url": "u", "pdf_url": "p",
             "published": "2024-01-01", "venue": "arXiv"}
    digest.run(papers=[paper])
    rec = digest.latest()["items"][0]
    monkeypatch.setattr(digest.profile, "build_profile", lambda: (_ for _ in ()).throw(AssertionError("slow rebuild")))
    assert digest.feedback(rec["id"], "ignored")["ok"]
    assert db.one("SELECT status FROM recommendations WHERE id=?", (rec["id"],))["status"] == "ignored"


def test_ignored_feedback_penalizes_related_papers():
    from app.discovery import profile

    paper = {"external_id": "2401.feedback-terms", "title": "Maritime Vessel Fusion", "authors": "A",
             "abstract": "AIS and radar fusion for maritime vessel tracking", "url": "u", "pdf_url": "p",
             "published": "2024-01-01", "venue": "arXiv"}
    digest.run(papers=[paper])
    rec = digest.latest()["items"][0]
    digest.feedback(rec["id"], "ignored")
    prof = profile.get()
    assert "maritime" in prof["avoid"]
    scored = digest.score_papers([
        {"external_id": "avoid", "title": "Maritime Radar Fusion", "abstract": "maritime radar"},
        {"external_id": "neutral", "title": "Reasoning Search", "abstract": "reasoning search"},
    ], prof)
    assert next(p["score"] for p in scored if p["external_id"] == "avoid") < next(
        p["score"] for p in scored if p["external_id"] == "neutral"
    )


def test_figure_extraction_skips_full_caption_pages(tmp_path, monkeypatch):
    import fitz

    from app.discovery import figures

    monkeypatch.setattr("app.config.settings.data_dir", str(tmp_path / "data"))
    doc = fitz.open()
    page = doc.new_page()
    page.insert_text((60, 80), "Figure 1: Method overview")
    pdf = doc.tobytes()
    doc.close()
    out = figures._extract_pdf(pdf, "figure-test", "rec-test")
    assert out["status"] == "ready"
    assert not out["items"]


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


def test_digest_does_not_repeat_existing_papers():
    paper = {"external_id": "2401.repeat", "title": "Repeatable Paper", "authors": "A",
             "abstract": "a paper about repeatable experiments", "url": "u", "pdf_url": "p",
             "published": "2024-01-01", "venue": "arXiv"}
    first = digest.run(papers=[paper])
    second = digest.run(papers=[paper])
    assert first["count"] == 1
    assert second["count"] == 1  # 未处理的 new 推荐允许在后续窗口再次出现
    assert db.one("SELECT status FROM recommendations WHERE run_id=?", (first["run_id"],))["status"] == "new"
    rec = digest.latest()["items"][0]
    digest.feedback(rec["id"], "ignored")
    third = digest.run(papers=[paper])
    assert third["count"] == 0


def test_profile_blacklist_from_feedback():
    res = pipeline.prepare(b"# X\n\nsome quantum text\n", "x.md")
    pipeline.run_ingest(res["source_id"], res["parsed"])
    from app.classify import tree

    db.x("UPDATE sources SET external_id=?, type='paper' WHERE id=?", ("e1", res["source_id"]))
    paper = tree.create_category("论文")
    db.x("INSERT INTO category_items(category_id, item_kind, item_id, score, origin) VALUES (?,?,?,?,?)",
         (paper, "source", res["source_id"], 1.0, "user"))
    papers = [{"external_id": "e1", "title": "Quantum thing", "authors": "a",
               "abstract": "quantum stuff", "url": "u", "pdf_url": "p", "published": "2024", "venue": "arXiv"}]
    digest.run(papers=papers)
    rec = digest.latest()["items"][0]
    digest.feedback(rec["id"], "blacklisted", terms=["quantum"])
    from app.discovery import profile

    assert "quantum" in profile.get()["blacklist"]


def test_profile_ignores_noted_recommendations_outside_paper_scope():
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

    # 推荐尚未归入「论文」分类，兴趣画像不读取它
    digest.feedback(rec["id"], "noted")
    assert "splatting" not in profile.get()["keywords"]


def test_noted_title_deduped_against_sources():
    """已入库来源与「记住」的推荐同名时，长窗权重只计一次（不双重加权）。"""
    from app.core import util
    from app.discovery import profile

    db.x("INSERT INTO sources(id, type, title, status, created_at) VALUES (?,?,?,?,?)",
         ("src_a", "paper", "Alpha Beta One", "ready", util.utcnow()))
    db.x("INSERT INTO sources(id, type, title, status, created_at) VALUES (?,?,?,?,?)",
         ("src_t", "paper", "Target Paper Alpha", "ready", util.utcnow()))
    cat = db.one("SELECT id FROM categories WHERE name='论文'")
    if not cat:
        from app.classify import tree

        cat = {"id": tree.create_category("论文")}
    db.x("INSERT INTO category_items(category_id, item_kind, item_id, score, origin) VALUES (?,?,?,?,?)",
         (cat["id"], "source", "src_a", 1.0, "user"))
    db.x("INSERT INTO category_items(category_id, item_kind, item_id, score, origin) VALUES (?,?,?,?,?)",
         (cat["id"], "source", "src_t", 1.0, "user"))
    papers = [
        {"external_id": "2401.44444", "title": "Target Paper Alpha", "authors": "A",
         "abstract": "target paper alpha.", "url": "u", "pdf_url": "p",
         "published": "2024-01-01", "venue": "arXiv"},
    ]
    digest.run(papers=papers)
    rec = digest.latest()["items"][0]
    digest.feedback(rec["id"], "noted")

    kws = profile.get()["keywords"]
    # 画像经过模型总结后顺序不再是频次排序，但同名来源不能重复贡献关键词。
    assert "one" in kws and "target" in kws
    assert kws.count("target") == 1


def test_profile_only_reads_paper_category_subtree():
    from app.classify import tree
    from app.discovery import profile

    paper = tree.create_category("论文")
    child = tree.create_category("多模态论文", paper)
    other = tree.create_category("附件")
    db.x("INSERT INTO sources(id, type, title, status, created_at) VALUES (?,?,?,?,?)",
         ("src_paper_scope", "paper", "Vision Language Alignment", "ready", util.utcnow()))
    db.x("INSERT INTO sources(id, type, title, status, created_at) VALUES (?,?,?,?,?)",
         ("src_other_scope", "text", "Cooking Recipes", "ready", util.utcnow()))
    db.x("INSERT INTO category_items(category_id, item_kind, item_id, score, origin) VALUES (?,?,?,?,?)",
         (child, "source", "src_paper_scope", 1.0, "user"))
    db.x("INSERT INTO category_items(category_id, item_kind, item_id, score, origin) VALUES (?,?,?,?,?)",
         (other, "source", "src_other_scope", 1.0, "user"))
    kws = profile.build_profile()["keywords"]
    assert "vision" in kws and "alignment" in kws
    assert "cooking" not in kws and "recipes" not in kws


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
