"""Paseo 统一搜索 API 回归。"""

from __future__ import annotations


def test_unified_search_returns_source_segment(client):
    from app.core import db

    db.x("INSERT INTO sources(id,type,title,authors,status,created_at) VALUES ('src_search','paper','对齐论文','作者','ready','2026-10-02')")
    db.x(
        "INSERT INTO segments(id,source_id,seq,kind,locator,text,hash) VALUES (?,?,?,?,?,?,?)",
        ("src_search-0", "src_search", 0, "para", '{"page": 4}', "强化学习对齐方法", "hash-search"),
    )
    r = client.get("/api/search", params={"q": "强化学习", "kind": "sources"})
    assert r.status_code == 200
    items = r.json()["items"]
    assert items and items[0]["source_id"] == "src_search"
    assert items[0]["title"] == "对齐论文"
