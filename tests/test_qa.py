"""检索层（app/qa/retrieval）：范围过滤回归。

QA agent（工具循环 / 全局综合）已随 Paseo 接入移除——库级问答由管理 agent 直接检索回答；
retrieval 模块保留，供 MCP kb_search / 雷达论文问答 / 深度研究共用。
"""

from __future__ import annotations

from app.core import db
from app.ingest import pipeline
from app.qa import retrieval


def _seed(text: str) -> str:
    res = pipeline.prepare(text.encode("utf-8"), "q.md")
    pipeline.run_ingest(res["source_id"], res["parsed"])
    return res["source_id"]


def test_source_scope_does_not_expand_through_related_note():
    a = _seed("# A\n\n来源 A。\n")
    b = _seed("# B\n\n来源 B。\n")
    note = db.one("SELECT id FROM notes ORDER BY created_at DESC LIMIT 1")
    db.x("UPDATE notes SET source_ids=? WHERE id=?", (f'["{a}", "{b}"]', note["id"]))
    assert retrieval.scope_source_ids({"source_ids": [a]}) == [a]
