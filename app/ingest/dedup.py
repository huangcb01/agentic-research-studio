"""入库去重：强信号（external_id / 内容哈希）自动合并；弱信号（标题语义相似）仅提示。"""

from __future__ import annotations

import hashlib
import logging

from app.core import db
from app.core.vectors import get_embedder, get_vector_store

log = logging.getLogger("kb.ingest.dedup")

# 向量检索显式用 cosine 度量（LanceDB .metric("cosine")）：cosine distance ∈ [0, 2]，
# 阈值 0.30 ≈ 余弦相似度 0.70（越小越像）
TITLE_DIST = 0.30


def content_hash(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def check(external_id: str, chash: str, title: str, authors: str) -> tuple[tuple | None, list[dict]]:
    """返回 (硬重复 or None, 弱候选列表)。"""
    hard = None
    soft: list[dict] = []
    ext = (external_id or "").strip()
    if ext:
        r = db.one("SELECT id, title, external_id FROM sources WHERE external_id=?", (ext,))
        if r:
            hard = (r, "external_id")
    if chash:
        r = db.one("SELECT id, title FROM sources WHERE dedup_key=?", (chash,))
        if r and (hard is None or r["id"] != hard[0]["id"]):
            hard = (r, "content-hash")
    if title:
        try:
            emb = get_embedder().embed([f"{title} {authors or ''}"])[0]
            exclude = hard[0]["id"] if hard else None
            for h in get_vector_store().search_titles([float(x) for x in emb], k=3):
                d = h.get("_distance")
                if d is None or h.get("id") == exclude:
                    continue
                if d < TITLE_DIST:
                    r = db.one("SELECT id, title, external_id FROM sources WHERE id=?", (h.get("id"),))
                    if r:
                        soft.append({"source": r, "distance": float(d)})
        except Exception as e:
            log.debug("title dedup search skipped: %s", e)
    return hard, soft
