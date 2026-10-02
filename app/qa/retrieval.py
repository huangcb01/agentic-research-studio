"""混合检索：向量 + FTS5(BM25) 召回 → 范围硬过滤 → 重排。范围是硬约束。"""

from __future__ import annotations

import logging

from app.core import db
from app.core.vectors import get_embedder, get_reranker, get_vector_store

log = logging.getLogger("kb.retrieval")


def scope_source_ids(scope: dict | None) -> list[str] | None:
    """把范围解析为允许的 source_id 集合；None 表示全库。"""
    scope = scope or {}
    sids: set[str] = set(scope.get("source_ids") or [])
    for nid in scope.get("note_ids") or []:
        from app.notes import service

        sids.update(service.source_ids_of(nid))
    if scope.get("category_id"):
        sids.update(r["item_id"] for r in db.q(
            "SELECT item_id FROM category_items WHERE category_id=? AND item_kind='source'", (scope["category_id"],)))
    return list(sids) if sids else None


def search(query: str, k: int = 8, scope: dict | None = None) -> list[dict]:
    allow = scope_source_ids(scope)
    query = (query or "").strip()
    if not query:
        return []

    cand: dict[str, dict] = {}
    try:
        vec = get_embedder().embed([query])[0]
        for h in get_vector_store().search_segments([float(x) for x in vec], k=k * 3, source_ids=allow):
            cand[h["id"]] = h
    except Exception as e:
        log.warning("vector recall degraded (FTS only): %s", e)
    for frow in db.fts_search_segments(query, limit=k * 3):
        if allow and frow["source_id"] not in allow:
            continue
        cand.setdefault(frow["id"], frow)

    docs = []
    for sid in list(cand):
        row = db.one(
            "SELECT id, source_id, seq, kind, heading_path, locator, text FROM segments WHERE id=?", (sid,)
        )
        if row:
            docs.append(dict(row))

    if not docs:
        return []
    top = get_reranker().rerank(query, [d["text"] for d in docs], top_k=k)
    out = []
    for idx, score in top:
        d = docs[idx]
        out.append({
            "segment_id": d["id"], "source_id": d["source_id"], "seq": d["seq"],
            "kind": d["kind"], "locator": d["locator"], "heading_path": d["heading_path"],
            "text": d["text"], "score": float(score),
        })
    return out[:k]


def read_segments(segment_ids: list[str]) -> list[dict]:
    out = []
    for sid in segment_ids[:20]:
        row = db.one("SELECT id, source_id, seq, kind, locator, text FROM segments WHERE id=?", (sid,))
        if row:
            out.append(dict(row))
    return out
