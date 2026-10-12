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


def test_qa_can_search_and_verify_note_sections():
    """笔记（包括用户批注所在小节）应能作为独立证据被检索和硬校验。"""
    _seed("# 笔记检索\n\n强化学习通过奖励信号优化策略。\n")
    note = db.one("SELECT id FROM notes ORDER BY created_at DESC LIMIT 1")
    section = db.one(
        "SELECT id, note_id, body_md FROM note_sections WHERE note_id=? ORDER BY seq LIMIT 1", (note["id"],)
    )
    from app.qa import retrieval

    hits = retrieval.search_notes("强化学习", k=5)
    assert any(h["section_id"] == section["id"] for h in hits)
    verified = agent.verify_citations(
        [{"note_id": note["id"], "section_id": section["id"], "quote": section["body_md"][:20]}],
        allow=None,
        note_allow=[note["id"]],
    )
    assert verified and verified[0]["verified"] is True


def test_citation_verification_enforces_empty_and_real_scope():
    a = _seed("# A\n\n来源 A 的内容。\n")
    b = _seed("# B\n\n来源 B 的内容。\n")
    aid = f"{a}-0"
    assert agent.verify_citations([{"segment_id": aid, "source_id": a, "quote": "来源 A"}], allow=[]) == []
    assert agent.verify_citations([{"segment_id": aid, "source_id": b, "quote": "来源 A"}], allow=[a]) == []


def test_source_scope_does_not_expand_through_related_note():
    from app.core import db
    from app.qa import retrieval

    a = _seed("# A\n\n来源 A。\n")
    b = _seed("# B\n\n来源 B。\n")
    note = db.one("SELECT id FROM notes ORDER BY created_at DESC LIMIT 1")
    db.x("UPDATE notes SET source_ids=? WHERE id=?", (f'[\"{a}\", \"{b}\"]', note["id"]))
    assert retrieval.scope_source_ids({"source_ids": [a]}) == [a]


def test_global_citations_must_come_from_current_evidence_pool(monkeypatch):
    sid = _seed("# G\n\n证据零。\n\n证据一。\n")
    from app.core import llm as llm_mod
    from app.qa import retrieval

    hit = retrieval.search("证据零", k=1)[0]
    monkeypatch.setattr(retrieval, "search", lambda *args, **kwargs: [hit])

    class Stub:
        def chat(self, *args, **kwargs):
            return llm_mod.LLMResult(content=f"结论 [[@src:{sid}#1]]")

    monkeypatch.setattr(llm_mod, "get_strong", lambda: Stub())
    out = agent.global_ask("问题")
    assert out["citations"] == []


def test_scoped_citations_must_come_from_current_tool_evidence():
    sid = _seed("# 范围\n\n可引用片段。\n")
    assert agent.verify_citations(
        [{"segment_id": f"{sid}-0", "source_id": sid, "quote": "可引用"}],
        allow=[sid], evidence_segments=set(),
    ) == []


# ============ A1 验收修复：拒答 nudge + LLM 失败优雅降级 ============

def test_nudge_state_logic():
    """nudge 状态机：连续 2 次空检索 / 连续 3 轮只搜索（弱命中）→ 触发；读片段重置。"""
    state = agent._qa_nudge_state()
    on_turn = agent._make_on_turn(state)
    assert on_turn(0, [("search", "[]")]) is None  # 第 1 次空：还早
    assert on_turn(1, [("search", "[]")]) is not None  # 连续 2 次空 → nudge

    state2 = agent._qa_nudge_state()
    ot2 = agent._make_on_turn(state2)
    ot2(0, [("search", "[]")])
    ot2(1, [("read_segments", "[{...}]")])
    assert ot2(2, [("search", "[]")]) is None  # 读过片段 → 空检索计数重置

    state3 = agent._qa_nudge_state()
    ot3 = agent._make_on_turn(state3)
    weak = '[{"text": "弱相关"}]'
    assert ot3(0, [("search", weak)]) is None
    assert ot3(1, [("search", weak)]) is None
    assert ot3(2, [("search", weak)]) is not None  # 连续 3 轮只搜索（有弱命中）→ nudge

    state4 = agent._qa_nudge_state()
    ot4 = agent._make_on_turn(state4)
    assert ot4(0, [("search_notes", "[]")]) is None
    assert ot4(1, [("search_notes", "[]")]) is not None


def test_refusal_nudge_ends_search_loop(monkeypatch):
    """agent 一直搜索不答时，nudge 使其转入拒答，而不是耗尽轮数。"""
    import json as _json

    from app.core import llm as llm_mod

    class StubLLM:
        def __init__(self):
            self.seen_roles: list[tuple[int, str]] = []  # (含 nudge 消息的下标, 其 role)

        def chat(self, messages, tools=None, temperature=0.2, max_tokens=8192):
            self.seen_roles = [
                (i, m.get("role", "")) for i, m in enumerate(messages)
                if "不要继续检索" in (m.get("content") or "")
            ]
            blob = _json.dumps(messages, ensure_ascii=False)
            if "不要继续检索" in blob:  # nudge 已送达
                return llm_mod.LLMResult(
                    tool_calls=[llm_mod.ToolCall("answer", {"answer": "库内未找到相关依据。", "citations": []})])
            n = sum(1 for m in messages if m.get("role") == "assistant")
            return llm_mod.LLMResult(tool_calls=[llm_mod.ToolCall("search", {"query": f"不存在的词 {n}"})])

    stub = StubLLM()
    monkeypatch.setattr(llm_mod, "get_strong", lambda: stub)
    result = agent.ask("Kubernetes 集群怎么配置？", max_turns=4)
    assert "未找到相关依据" in result["answer"], f"未拒答: {result['answer']!r}"
    assert result.get("truncated") is False, "nudge 后仍耗尽轮数"
    assert stub.seen_roles and all(r == "user" for _, r in stub.seen_roles), \
        f"nudge 必须用 user 角色送达（中途 system 会被网关 400）: {stub.seen_roles}"
    n_search = sum(1 for s in result["steps"] if s["name"] == "search")
    assert n_search <= 3, f"nudge 后还在搜索: {n_search}"


def test_graceful_llm_failure_returns_error_result(monkeypatch):
    """LLM 网关持续失败时，agent 返回带 error 的结果（可落盘），而不是抛异常留下断档历史。"""
    from app.core import llm as llm_mod

    class BoomLLM:
        def chat(self, messages, tools=None, temperature=0.2, max_tokens=8192):
            raise RuntimeError("gateway 500")

    monkeypatch.setattr(llm_mod, "get_strong", lambda: BoomLLM())
    result = agent.ask("什么是强化学习？", max_turns=3)
    assert result.get("error"), "应有 error 字段"
    assert "回答失败" in result["answer"]
    assert result.get("truncated") is True
