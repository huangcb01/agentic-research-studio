"""入库管线端到端（mock LLM + hash 嵌入）：文件 → 源 + 片段 + 笔记 + 锚点 + BibTeX。"""

from __future__ import annotations

from app.core import db
from app.ingest import pipeline
from app.notes import bibtex, service


def _ingest(data: bytes, name: str, **kw):
    res = pipeline.prepare(data, name, **kw)
    assert "duplicate_of" not in res
    out = pipeline.run_ingest(res["source_id"], res["parsed"])
    return res, out


def test_ingest_text_end_to_end():
    data = "# 测试文档\n\n这是关于大语言模型对齐的一段话。\n\n第二段讲强化学习奖励。\n".encode()
    res, out = _ingest(data, "doc.md")
    src = db.one("SELECT * FROM sources WHERE id=?", res["source_id"])
    assert src["status"] == "ready"
    assert out["segments"] >= 2
    segs = db.q("SELECT * FROM segments WHERE source_id=?", res["source_id"])
    assert len(segs) == out["segments"]
    note = db.one("SELECT * FROM notes WHERE id=?", out["note_id"])
    assert note
    md = service.read_note(out["note_id"])
    assert "auto:begin:overview" in md
    assert "[[@src:" not in md  # 笔记不再插入来源片段锚点
    assert bibtex.resolve(res["source_id"]).strip()


def test_dedup_by_external_id():
    a = pipeline.prepare(b"# X\n\nhello transformer\n", "a.pdf", external_id="2401.00001")
    out = pipeline.run_ingest(a["source_id"], a["parsed"])
    b = pipeline.prepare(b"# X\n\nhello transformer\n", "b.pdf", external_id="2401.00001")
    assert "duplicate_of" in b
    assert b["duplicate_of"] == a["source_id"]
    assert b["reason"] == "external_id"
    _ = out


def test_dedup_by_content_hash():
    same = "# 同源\n\n完全相同的内容。\n".encode()
    a = pipeline.prepare(same, "a.txt")
    pipeline.run_ingest(a["source_id"], a["parsed"])
    b = pipeline.prepare(same, "b.txt")
    assert b.get("reason") == "content-hash"
    assert b["duplicate_of"] == a["source_id"]


def test_segments_have_locators_and_fts():
    data = ("# 标题\n\n第一段内容关于注意力机制。\n\n\n## 第二节\n\n第二段讲归一化层。\n").encode()
    res, _ = _ingest(data, "s.md")
    rows = db.q("SELECT heading_path, locator, text FROM segments WHERE source_id=? ORDER BY seq", (res["source_id"],))
    assert any(r["heading_path"] for r in rows)
    hits = db.fts_search_segments("注意力", 5)
    assert any(h["source_id"] == res["source_id"] for h in hits)
