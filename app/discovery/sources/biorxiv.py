"""bioRxiv 抓取（P2 多源雷达）：官方 API，返回与 arxiv.fetch 相同的 paper dict 结构。"""

from __future__ import annotations

import httpx


def fetch(categories: list[str], limit: int = 20) -> list[dict]:
    import datetime

    today = datetime.date.today()
    r = httpx.get(
        "https://api.biorxiv.org/details/biorxiv",
        params={"from-date": (today - datetime.timedelta(days=14)).isoformat(),
                "to-date": today.isoformat(), "cursor": "*"},
        timeout=60,
    )
    r.raise_for_status()
    collection = r.json().get("collection", [])
    out = []
    for p in collection[:limit]:
        doi = p.get("doi", "")
        if not doi:
            continue
        out.append({
            "external_id": f"doi:{doi}",
            "title": (p.get("title") or "").strip(),
            "authors": "; ".join(p.get("authors", "").split("; ")[:10]),
            "abstract": (p.get("abstract") or "")[:2000],
            "url": f"https://www.biorxiv.org/content/{doi}v1",
            "pdf_url": f"https://www.biorxiv.org/content/biorxiv.{doi}v1.full.pdf",
            "published": (p.get("date") or "")[:10],
            "venue": "bioRxiv",
            "category": "",
        })
    return out
