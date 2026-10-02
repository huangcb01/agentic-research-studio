"""arXiv 抓取：export API（Atom）。parse_atom 为纯函数，便于离线测试。"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from urllib.parse import quote

import httpx

_NS = {"a": "http://www.w3.org/2005/Atom", "arxiv": "http://arxiv.org/schemas/atom"}


def parse_atom(xml_text: str) -> list[dict]:
    root = ET.fromstring(xml_text)
    out = []
    for e in root.findall("a:entry", _NS):
        raw_id = e.findtext("a:id", default="", namespaces=_NS) or ""
        m = re.search(r"abs/([^v]+(?:\.\d+)?)(v(\d+))?", raw_id)
        aid = m.group(1) if m else raw_id
        latest_version = int(m.group(3)) if (m and m.group(3)) else 1
        title = " ".join((e.findtext("a:title", default="", namespaces=_NS) or "").split())
        summary = " ".join((e.findtext("a:summary", default="", namespaces=_NS) or "").split())
        authors = "; ".join(
            (a.findtext("a:name", default="", namespaces=_NS) or "") for a in e.findall("a:author", _NS)
        )
        published = (e.findtext("a:published", default="", namespaces=_NS) or "")[:10]
        primary = e.findtext("arxiv:primary_category", default="", namespaces=_NS) or ""
        out.append({
            "external_id": aid, "title": title, "authors": authors, "abstract": summary,
            "url": f"https://arxiv.org/abs/{aid}", "pdf_url": f"https://arxiv.org/pdf/{aid}",
            "published": published, "venue": "arXiv", "category": primary,
            "latest_version": latest_version,
        })
    return out


def fetch(categories: list[str], limit: int = 40) -> list[dict]:
    q = " OR ".join(f"cat:{c}" for c in categories)
    url = (
        "https://export.arxiv.org/api/query?"
        f"search_query={quote(q)}&sortBy=submittedDate&sortOrder=descending&max_results={limit}"
    )
    r = httpx.get(url, timeout=60, follow_redirects=True)
    r.raise_for_status()
    return parse_atom(r.text)


def search(query: str, limit: int = 10) -> list[dict]:
    """按关键词检索 arXiv（Deep Research 的检索腿）。"""
    q = f'all:"{query}"'
    url = (
        "https://export.arxiv.org/api/query?"
        f"search_query={quote(q)}&sortBy=relevance&max_results={limit}"
    )
    r = httpx.get(url, timeout=60, follow_redirects=True)
    r.raise_for_status()
    return parse_atom(r.text)


def version_info(arxiv_id: str) -> dict:
    """取某论文最新版本号（P2 版本跟踪）。尽力而为，失败返回 {}。"""
    try:
        entries = fetch_by_id(arxiv_id)
    except Exception:
        return {}
    if not entries:
        return {}
    e = entries[0]
    return {"external_id": e["external_id"], "latest_version": int(e.get("latest_version") or 1),
            "published": e["published"], "title": e["title"]}


def fetch_by_id(arxiv_id: str) -> list[dict]:
    url = f"https://export.arxiv.org/api/query?id_list={arxiv_id}"
    r = httpx.get(url, timeout=30, follow_redirects=True)
    r.raise_for_status()
    return parse_atom(r.text)
