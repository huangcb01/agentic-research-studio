"""每日雷达：Atom 解析 + 打分/画像/反馈闭环（离线，注入论文）。"""

from __future__ import annotations

from app.core import db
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
