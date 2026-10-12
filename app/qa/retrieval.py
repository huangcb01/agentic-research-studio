"""混合检索：来源片段与笔记小节，各自执行范围过滤、排名融合与有限候选重排。"""

from __future__ import annotations

import json
import logging

from app.config import settings
from app.core import db
from app.core.vectors import get_embedder, get_reranker, get_vector_store

log = logging.getLogger("kb.retrieval")


def _scoped(scope: dict) -> bool:
    return any(key in scope for key in ("source_ids", "note_ids", "category_id"))


def scope_note_ids(scope: dict | None) -> list[str] | None:
    scope = scope or {}
    if not _scoped(scope):
        return None
    nids = set(scope.get("note_ids") or [])
    sids = set(scope.get("source_ids") or [])
    if scope.get("category_id"):
        for row in db.q("SELECT item_kind, item_id FROM category_items WHERE category_id=?", (scope["category_id"],)):
            (nids if row["item_kind"] == "note" else sids).add(row["item_id"])
    if sids:
        for row in db.q("SELECT id, source_ids FROM notes"):
            try:
                if set(json.loads(row["source_ids"] or "[]")) & sids:
                    nids.add(row["id"])
            except (TypeError, ValueError):
                log.warning("invalid note source_ids: %s", row["id"])
    return sorted(nids)


def scope_source_ids(scope: dict | None) -> list[str] | None:
    """None 表示全库，[] 表示指定范围内没有来源（绝不扩展到全库）。"""
    scope = scope or {}
    if not _scoped(scope):
        return None
    sids = set(scope.get("source_ids") or [])
    if scope.get("category_id"):
        sids.update(r["item_id"] for r in db.q(
            "SELECT item_id FROM category_items WHERE category_id=? AND item_kind='source'", (scope["category_id"],)))
    # 只有显式选中的笔记或分类下的笔记可以补充来源范围；
    # source_ids 对应的笔记不能反向把它们关联的其他来源扩进范围。
    note_scope = set(scope.get("note_ids") or [])
    if scope.get("category_id"):
        note_scope.update(r["item_id"] for r in db.q(
            "SELECT item_id FROM category_items WHERE category_id=? AND item_kind='note'",
            (scope["category_id"],),
        ))
    for nid in note_scope:
        row = db.one("SELECT source_ids FROM notes WHERE id=?", (nid,))
        if row:
            try:
                sids.update(json.loads(row["source_ids"] or "[]"))
            except (TypeError, ValueError):
                log.warning("invalid note source_ids: %s", nid)
    return sorted(sids)


def _ranked_ids(vector_hits: list[dict], text_hits: list[dict], k: int) -> list[str]:
    """RRF 排名融合；每路保留独立排名，重排预算不会偏向某一路。"""
    scores: dict[str, float] = {}
    for hits in (vector_hits, text_hits):
        for rank, hit in enumerate(hits, 1):
            sid = hit["id"]
            scores[sid] = scores.get(sid, 0) + 1 / (60 + rank)
    limit = max(k, settings.rerank_candidates)
    return sorted(scores, key=lambda sid: -scores[sid])[:limit]


def search(query: str, k: int = 8, scope: dict | None = None) -> list[dict]:
    allow = scope_source_ids(scope)
    query = (query or "").strip()
    k = max(1, min(int(k), 20))
    if not query or allow == []:
        return []
    hits: list[dict] = []
    try:
        vec = get_embedder().embed([query])[0]
        hits = get_vector_store().search_segments([float(x) for x in vec], k=k * 3, source_ids=allow)
    except Exception as e:
        log.warning("vector recall degraded (FTS only): %s", e)
    text_hits = db.fts_search_segments(query, limit=k * 3, source_ids=allow)
    docs = []
    for sid in _ranked_ids(hits, text_hits, k):
        row = db.one("SELECT id, source_id, seq, kind, heading_path, locator, text FROM segments WHERE id=?", (sid,))
        if row and (allow is None or row["source_id"] in allow):
            docs.append(row)
    if not docs:
        return []
    top = get_reranker().rerank(query, [d["text"] for d in docs], top_k=k)
    return [dict(docs[idx]) | {"segment_id": docs[idx]["id"], "score": float(score)} for idx, score in top][:k]


def read_segments(segment_ids: list[str], scope: dict | None = None) -> list[dict]:
    allow = scope_source_ids(scope)
    out = []
    for sid in segment_ids[:20]:
        row = db.one("SELECT id, source_id, seq, kind, locator, text FROM segments WHERE id=?", (sid,))
        if row and (allow is None or row["source_id"] in allow):
            out.append(row)
    return out


def search_notes(query: str, k: int = 6, scope: dict | None = None) -> list[dict]:
    """全文与小节向量召回均覆盖用户区；旧库在迁移后即可用全文检索。"""
    allow = scope_note_ids(scope)
    query = (query or "").strip()
    k = max(1, min(int(k), 20))
    if not query or allow == []:
        return []
    hits: list[dict] = []
    try:
        vec = get_embedder().embed([query])[0]
        hits = get_vector_store().search_note_sections([float(x) for x in vec], k=k * 3, note_ids=allow)
    except Exception as e:
        log.warning("note vector recall degraded (FTS only): %s", e)
    text_hits = db.fts_search_note_sections(query, limit=k * 3, note_ids=allow)
    ids = _ranked_ids(hits, text_hits, k)
    docs = read_note_sections(ids, scope=scope)
    if not docs:
        return []
    top = get_reranker().rerank(query, [d["text"] for d in docs], top_k=k)
    return [dict(docs[idx]) | {"section_id": docs[idx]["id"], "score": float(score)} for idx, score in top][:k]


def read_note_sections(section_ids: list[str], scope: dict | None = None) -> list[dict]:
    allow = scope_note_ids(scope)
    out = []
    for sid in section_ids[:20]:
        row = db.one(
            "SELECT ns.id, ns.note_id, ns.seq, ns.kind, ns.heading, ns.body_md, n.title "
            "FROM note_sections ns JOIN notes n ON n.id=ns.note_id WHERE ns.id=?", (sid,)
        )
        if row and (allow is None or row["note_id"] in allow):
            out.append(row | {"text": row["body_md"]})
    return out
