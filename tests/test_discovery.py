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


def test_figures_api_reports_cache_dir(client):
    """就绪的图列表带上缓存目录的绝对路径（Paseo 插件据此用内置文件查看器打开原图）。"""
    import fitz

    from app.core import db
    from app.discovery import figures

    db.x("INSERT INTO papers(id, external_id, origin, title) VALUES (?,?,?,?)",
         ("p-fig", "figure-api", "manual", "Figure API"))
    db.x("INSERT INTO recommendations(id, run_id, paper_id, ts) VALUES (?,?,?,?)",
         ("rec-fig", "run-fig", "p-fig", "2026-01-01T00:00:00"))
    cache_dir = figures.dir_of("figure-api")
    cache_dir.mkdir(parents=True)
    fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 40, 30)).save(str(cache_dir / "image-0.png"))
    figures._write_manifest("figure-api", {
        "status": "ready", "extractor": figures._EXTRACTOR_VERSION,
        "items": [{"kind": "image", "page": 1, "caption": "Figure 1: overview",
                   "filename": "image-0.png", "width": 40, "height": 30}],
    })

    out = client.get("/api/digest/rec-fig/figures").json()

    assert out["status"] == "ready"
    assert out["dir"] == str(cache_dir)
    assert out["items"][0]["url"].endswith("/figures/file/image-0.png")


def _recommend(client, paper_id: str, external_id: str, pdf_url: str, rec_id: str):
    from app.core import db

    db.x("INSERT INTO papers(id, external_id, origin, title, pdf_url) VALUES (?,?,?,?,?)",
         (paper_id, external_id, "arxiv", f"Paper {external_id}", pdf_url))
    db.x("INSERT INTO recommendations(id, run_id, paper_id, ts) VALUES (?,?,?,?)",
         (rec_id, f"run-{rec_id}", paper_id, "2026-01-01T00:00:00"))


def test_paper_pdf_is_downloaded_once_into_cache(client, monkeypatch):
    """未入库的论文：按需下载到缓存，之后直接用缓存；文件名即 external_id（标签页标题）。"""
    import httpx

    from app.discovery import pdf_cache

    _recommend(client, "p-pdf", "2401.33333", "https://arxiv.org/pdf/2401.33333", "rec-pdf")
    calls = []

    def fake_get(url, **kwargs):
        calls.append(url)
        assert "AgenticKnowledgeBase" in kwargs["headers"]["User-Agent"]
        return httpx.Response(200, content=b"%PDF-1.4 fake", request=httpx.Request("GET", url))

    monkeypatch.setattr(pdf_cache.httpx, "get", fake_get)
    monkeypatch.setattr(pdf_cache.arxiv, "_throttle", lambda: None)

    cached = pdf_cache.cache_path("2401.33333")

    assert client.get("/api/digest/rec-pdf/pdf").json() == {"path": str(cached)}
    assert cached.name == "2401.33333.pdf"
    assert cached.read_bytes().startswith(b"%PDF")
    assert calls == ["https://arxiv.org/pdf/2401.33333"]
    # 第二次不再下载
    assert client.get("/api/digest/rec-pdf/pdf").json() == {"path": str(cached)}
    assert len(calls) == 1
    assert not list(cached.parent.glob("*.tmp")), "临时文件不残留"


def test_paper_pdf_prefers_ingested_source_file(client, monkeypatch):
    """已入库的论文：给来源原件，不下载。"""
    import fitz

    from app.discovery import pdf_cache

    doc = fitz.open()
    doc.new_page()
    pdf_bytes = doc.tobytes()
    doc.close()
    prepared = pipeline.prepare(pdf_bytes, "2401.44444.pdf", "paper",
                                external_id="2401.44444", url="https://arxiv.org/abs/2401.44444")
    pipeline.run_ingest(prepared["source_id"], prepared["parsed"])
    _recommend(client, "p-ing", "2401.44444", "https://arxiv.org/pdf/2401.44444", "rec-ing")

    def no_download(url):
        raise AssertionError(f"must not download, the source file exists: {url}")

    monkeypatch.setattr(pdf_cache, "_download", no_download)

    out = client.get("/api/digest/rec-ing/pdf").json()

    assert out["path"].endswith("/2401.44444.pdf")
    assert "/notes/" in out["path"]
    assert not pdf_cache.cache_path("2401.44444").exists()


def test_paper_pdf_errors(client, monkeypatch):
    """下载失败 → 502；没有 PDF 地址 / 推荐不存在 → 404。"""
    from app.discovery import pdf_cache

    _recommend(client, "p-fail", "2401.55555", "https://arxiv.org/pdf/2401.55555", "rec-fail")
    _recommend(client, "p-nopdf", "2401.66666", "", "rec-nopdf")

    def not_a_pdf(url):
        raise ValueError("下载内容不是 PDF")

    monkeypatch.setattr(pdf_cache, "_download", not_a_pdf)

    failed = client.get("/api/digest/rec-fail/pdf")
    assert failed.status_code == 502
    assert "下载内容不是 PDF" in failed.json()["detail"]
    assert client.get("/api/digest/rec-nopdf/pdf").status_code == 404
    assert client.get("/api/digest/rec-missing/pdf").status_code == 404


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
