"""笔记核心回归：重新生成（整篇 / 单节）后，用户内容逐字节不变。"""

from __future__ import annotations

from app.notes import generator, sections

USER_SNIPPET = "## 我的笔记\n用户手写的一句话，保留特殊字符 é → x []{} `code`。\n\n第二行用户内容。\n\n"


def _mk_md() -> str:
    return (
        "---\ntitle: T\ntype: note\nsource_ids: [s1]\ncategory: \ntags: []\n---\n"
        "<!-- auto:begin:overview -->\nold overview\n<!-- auto:end:overview -->\n\n"
        f"{USER_SNIPPET}"
        "<!-- auto:begin:points -->\n- old point\n<!-- auto:end:points -->\n"
    )


def test_user_text_byte_identical_after_full_regen():
    md = _mk_md()
    before = sections.parse_note(md).user_text()
    new_md = generator.generate_note_md("T", ["s1"], existing_md=md)  # mock LLM
    after = sections.parse_note(new_md).user_text()
    assert after == before, "用户区内容在重新生成后被改动！"
    # auto 区确实被重写
    assert sections.auto_bodies(new_md)["overview"].strip() != "old overview"


def test_user_text_byte_identical_after_section_regen():
    md = _mk_md()
    before = sections.parse_note(md).user_text()
    old_overview = sections.auto_bodies(md)["overview"]
    new_md = generator.regenerate_section_md(md, "points", ["s1"])
    assert sections.parse_note(new_md).user_text() == before
    # 其它 auto 块逐字节不动
    assert sections.auto_bodies(new_md)["overview"] == old_overview
    # 目标块变了
    assert sections.auto_bodies(new_md)["points"].strip() != "- old point"


def test_replace_auto_appends_missing_key():
    md = "---\ntitle: T\n---\nhello\n"
    out = sections.replace_auto(md, "points", "- x")
    assert "<!-- auto:begin:points -->" in out and "<!-- auto:end:points -->" in out
    assert sections.auto_bodies(out)["points"].strip() == "- x"


def test_anchor_markers_preserved_and_parsed():
    md = "---\ntitle: T\n---\n- 见 `[[@src:s1#3]]` 原文\n"
    from app.notes import anchors

    a = anchors.extract(md)
    assert a == [{"source_id": "s1", "seq": 3, "segment_id": "s1-3"}]
    assert "[[@src" not in anchors.strip(md)


def test_generator_drops_invalid_anchors_if_model_still_emits(monkeypatch):
    """生成器只保留能命中当前来源片段的锚点。"""
    from app.core import llm as llm_mod

    class _BadLLM:
        def chat(self, messages, **kw):
            return llm_mod.LLMResult(
                content=(
                    "<!-- auto:begin:overview -->\n概括 `[[@src:s1#3]]`\n<!-- auto:end:overview -->\n"
                    "<!-- auto:begin:points -->\n- 要点 `[[@src:s1#4]]`\n<!-- auto:end:points -->\n"
                )
            )

    monkeypatch.setattr(llm_mod, "get_strong", lambda: _BadLLM())
    md = generator.generate_note_md("T", ["s1"])
    assert "[[@src:" not in md
    assert sections.auto_bodies(md)["overview"].strip() == "概括"


def test_generator_keeps_valid_anchors(monkeypatch):
    from app.core import db
    from app.core import llm as llm_mod

    db.x("INSERT INTO sources(id,type,title,status,created_at) VALUES ('s1','paper','T','ready','2026-10-02')")
    db.x("INSERT INTO segments(id,source_id,seq,kind,locator,text,hash) VALUES ('s1-3','s1',3,'para','{}','证据','h')")

    class _CitingLLM:
        def chat(self, messages, **kw):
            return llm_mod.LLMResult(content="<!-- auto:begin:overview -->\n结论 `[[@src:s1#3]]`\n<!-- auto:end:overview -->")

    monkeypatch.setattr(llm_mod, "get_strong", lambda: _CitingLLM())
    md = generator.generate_note_md("T", ["s1"])
    assert "[[@src:s1#3]]" in md
