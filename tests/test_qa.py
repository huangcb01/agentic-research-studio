"""QA agent：工具循环 + 硬引用校验。"""

from __future__ import annotations

from app.core import db
from app.ingest import pipeline
from app.qa import agent


def _seed(text: str) -> str:
    res = pipeline.prepare(text.encode("utf-8"), "q.md")
    pipeline.run_ingest(res["source_id"], res["parsed"])
    return res["source_id"]


def test_qa_returns_verified_citations():
    sid = _seed("# 对齐\n\n强化学习通过奖励信号让智能体优化策略，是 LLM 对齐的核心方法。\n")
    result = agent.ask("什么是强化学习对齐？", scope={"source_ids": [sid]})
    assert result["answer"]
    assert result["citations"], "应有已核验引用"
    for c in result["citations"]:
        assert c["verified"] is True
        row = db.one("SELECT text FROM segments WHERE id=?", (c["segment_id"],))
        assert row is not None


def test_citation_verification_drops_fabricated_quote():
    sid = _seed("# 对齐\n\n注意力机制是核心组件。\n")
    ok = agent.verify_citations(
        [{"segment_id": f"{sid}-0", "source_id": sid, "quote": "注意力机制是核心组件"}], allow=[sid]
    )
    assert len(ok) == 1 and ok[0]["verified"]
    bad = agent.verify_citations(
        [{"segment_id": f"{sid}-0", "source_id": sid, "quote": "这段原文里根本不存在的话"}], allow=[sid]
    )
    assert bad == []  # 硬校验：无法在片段中定位的引用被丢弃


def test_qa_scope_is_hard_constraint():
    _a = _seed("# A\n\n来源甲的独有问题：苹果派怎么做。\n")
    b = _seed("# B\n\n来源乙的内容：量子退火。\n")
    # 范围限定到 b，检索不应命中 a 的片段
    hits = agent._execute("search", {"query": "苹果派怎么做", "k": 5}, {"scope": {"source_ids": [b]}})[0]
    import json as _json

    rows = _json.loads(hits)
    assert all(r["source_id"] == b for r in rows), "范围外片段泄漏！"
