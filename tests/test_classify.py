"""自动分类 + 用户反馈闭环。"""

from __future__ import annotations

from app.classify import tree
from app.core import db
from app.ingest import pipeline


def test_on_ingest_assigns_category():
    res = pipeline.prepare(b"# Transformer\n\nattention is all you need.\n", "t.md")
    pipeline.run_ingest(res["source_id"], res["parsed"])
    cats = db.q("SELECT category_id FROM category_items WHERE item_kind='source' AND item_id=?", (res["source_id"],))
    assert cats, "应至少归入一个主题"


def test_move_item_records_feedback():
    res = pipeline.prepare(b"# A\n\nalpha topic\n", "a.md")
    pipeline.run_ingest(res["source_id"], res["parsed"])
    row = db.one("SELECT category_id FROM category_items WHERE item_kind='source' AND item_id=?", (res["source_id"],))
    cid2 = tree.create_category("其它")
    tree.move_item("source", res["source_id"], row["category_id"], cid2)
    fb = db.one("SELECT * FROM classification_feedback")
    assert fb and fb["to_cat"] == cid2


def test_recluster_produces_categories():
    pipeline.prepare("# LLM 对齐\n\nreinforcement learning alignment.\n".encode(), "1.md")
    pipeline.prepare("# LLM 推理\n\ninference optimization for models.\n".encode(), "2.md")
    out = tree.recluster()
    assert out["clusters"] >= 1
    assert len(db.q("SELECT * FROM categories")) >= 1
