"""OpenReview 抓取（P2 多源雷达）。返回与 arxiv.fetch 相同的 paper dict 结构。"""

from __future__ import annotations

import logging

import httpx

log = logging.getLogger("kb.openreview")


def fetch(categories: list[str], limit: int = 20) -> list[dict]:
    """按最近活动抓 OpenReview 论文（官方 API v2 的 notes/search，best-effort）。"""
    out: list[dict] = []
    try:
        # arXiv 分类名（如 cs.CL）作为 OpenReview 全文检索词的 best-effort 映射
        r = httpx.get(
            "https://api2.openreview.net/notes/search",
            params={"query": " OR ".join(categories) if categories else "", "limit": limit, "source": "forum"},
            timeout=60,
            follow_redirects=True,
        )
        r.raise_for_status()
        for n in r.json().get("notes", []):
            c = n.get("content", {})
            title = c.get("title")
            if isinstance(title, dict):
                title = title.get("value", "")
            abs_ = c.get("abstract", "")
            if isinstance(abs_, dict):
                abs_ = abs_.get("value", "")
            authors = c.get("authors", "")
            if isinstance(authors, dict):
                authors = authors.get("value", "")
            if not title:
                continue
            forum = n.get("forum", "")
            out.append({
                "external_id": f"or:{forum}",
                "title": str(title),
                "authors": "; ".join(authors) if isinstance(authors, list) else str(authors),
                "abstract": str(abs_ or "")[:2000],
                "url": f"https://openreview.net/forum?id={forum}",
                "pdf_url": "",
                "published": "",
                "venue": "OpenReview",
                "category": "",
            })
    except Exception as e:
        log.warning("openreview fetch failed: %s", e)
        return []
    return out[:limit]
