"""统一搜索 API：来源片段与笔记小节共用混合检索。"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException

from app.core import db
from app.qa import retrieval

router = APIRouter()


@router.get("")
def search(q: str = "", kind: str = "all", limit: int = 20, offset: int = 0):
    query = (q or "").strip()
    if not query:
        return {"items": []}
    if kind not in {"all", "sources", "notes"}:
        raise HTTPException(400, "kind must be all, sources or notes")
    k = max(1, min(int(limit), 50))
    start = max(0, int(offset))
    recall_k = min(50, k + start)
    items: list[dict] = []
    if kind in {"all", "sources"}:
        for row in retrieval.search(query, k=recall_k):
            source = db.one("SELECT title, authors FROM sources WHERE id=?", (row["source_id"],)) or {}
            items.append({
                "kind": "source",
                "id": row["segment_id"],
                "source_id": row["source_id"],
                "seq": row["seq"],
                "title": source.get("title") or row["source_id"],
                "authors": source.get("authors") or "",
                "text": row["text"],
                "locator": row.get("locator") or "{}",
                "score": row.get("score", 0),
            })
    if kind in {"all", "notes"}:
        for row in retrieval.search_notes(query, k=recall_k):
            items.append({
                "kind": "note",
                "id": row["section_id"],
                "note_id": row["note_id"],
                "title": row.get("title") or row["note_id"],
                "heading": row.get("heading") or "",
                "text": row.get("text") or "",
                "score": row.get("score", 0),
            })
    items.sort(key=lambda x: -float(x.get("score", 0)))
    return {"items": items[start : start + k], "offset": start, "limit": k}
