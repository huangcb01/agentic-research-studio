"""Paper sources 统一入口：arxiv / openreview / biorxiv（P2 多源，配置化）。

fetch_all 按 settings.radar_sources 分发，逐源尽力而为（单源失败不影响其他源），
并应用忽略规则（glob 匹配标题/作者）。
"""

from __future__ import annotations

import fnmatch

from app.config import settings


def _fetch_one(name: str, categories: list[str], limit: int) -> list[dict]:
    if name == "arxiv":
        from . import arxiv

        return arxiv.fetch(categories, limit)
    if name == "openreview":
        from . import openreview

        return openreview.fetch(categories, limit)
    if name == "biorxiv":
        from . import biorxiv

        return biorxiv.fetch(categories, limit)
    return []


def apply_ignores(papers: list[dict], globs: list[str] | None = None) -> list[dict]:
    globs = globs if globs is not None else settings.radar_ignore_globs
    if not globs:
        return papers
    out = []
    for p in papers:
        hay = f"{p.get('title', '')} {p.get('authors', '')}"
        if any(fnmatch.fnmatch(hay.lower(), g.lower()) for g in globs if g):
            continue
        out.append(p)
    return out


def fetch_all(categories: list[str], limit: int = 40) -> list[dict]:
    per = max(5, limit // max(1, len(settings.radar_sources or ["arxiv"])))
    out: list[dict] = []
    seen: set[str] = set()
    for name in settings.radar_sources or ["arxiv"]:
        try:
            for p in _fetch_one(name, categories, per):
                key = p.get("external_id") or p.get("url", "")
                if key and key not in seen:
                    seen.add(key)
                    out.append(p)
        except Exception:
            continue  # 单源失败不阻塞
    return apply_ignores(out)[: max(limit, 1)]
