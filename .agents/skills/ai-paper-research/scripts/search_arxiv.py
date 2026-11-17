#!/usr/bin/env python3
"""Search AI/ML papers from arXiv Atom API and emit a JSON array."""

from __future__ import annotations

import argparse
import json
import re
import sys
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

DEFAULT_CATEGORIES = ("cs.AI", "cs.LG", "cs.CL", "cs.CV", "cs.NE", "stat.ML")
ATOM = "http://www.w3.org/2005/Atom"
ARXIV = "http://arxiv.org/schemas/atom"


def _text(parent: ET.Element, path: str) -> str:
    return " ".join((parent.findtext(path, default="", namespaces={"a": ATOM, "arxiv": ARXIV}) or "").split())


def parse_atom(xml: str) -> list[dict]:
    root = ET.fromstring(xml)
    out = []
    for entry in root.findall(f"{{{ATOM}}}entry"):
        raw_id = _text(entry, "a:id")
        m = re.search(r"abs/([^v]+?)(?:v(\d+))?$", raw_id)
        arxiv_id = m.group(1) if m else raw_id.rsplit("/", 1)[-1]
        version = int(m.group(2)) if m and m.group(2) else 1
        cats = [c.attrib.get("term", "") for c in entry.findall(f"{{{ARXIV}}}primary_category")]
        cats += [c.attrib.get("term", "") for c in entry.findall(f"{{{ATOM}}}category")]
        cats = list(dict.fromkeys(c for c in cats if c))
        out.append({
            "external_id": f"arxiv:{arxiv_id}",
            "arxiv_id": arxiv_id,
            "version": version,
            "title": _text(entry, "a:title"),
            "authors": [a.findtext(f"{{{ATOM}}}name", default="") for a in entry.findall(f"{{{ATOM}}}author")],
            "abstract": _text(entry, "a:summary"),
            "published": _text(entry, "a:published"),
            "updated": _text(entry, "a:updated"),
            "categories": cats,
            "url": f"https://arxiv.org/abs/{arxiv_id}",
            "pdf_url": f"https://arxiv.org/pdf/{arxiv_id}",
            "source": "arxiv",
        })
    return out


def search(query: str, categories: list[str], limit: int, start: str = "", end: str = "") -> list[dict]:
    cat_query = " OR ".join(f"cat:{c}" for c in categories)
    q = f'all:"{query}" AND ({cat_query})'
    if start or end:
        q += f" AND submittedDate:[{start or '000001010000'} TO {end or '999912312359'}]"
    params = urllib.parse.urlencode({"search_query": q, "sortBy": "relevance", "sortOrder": "descending", "max_results": limit})
    req = urllib.request.Request(
        f"https://export.arxiv.org/api/query?{params}",
        headers={"User-Agent": "agentic-kb-ai-paper-research/1.0"},
    )
    with urllib.request.urlopen(req, timeout=60) as response:
        return parse_atom(response.read().decode("utf-8"))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("query")
    ap.add_argument("--categories", default=",".join(DEFAULT_CATEGORIES))
    ap.add_argument("--limit", type=int, default=20)
    ap.add_argument("--start", help="YYYYMMDD0000")
    ap.add_argument("--end", help="YYYYMMDD2359")
    ap.add_argument("--output", help="write JSON to this path instead of stdout")
    args = ap.parse_args()
    rows = search(args.query, [x.strip() for x in args.categories.split(",") if x.strip()], max(1, min(args.limit, 200)), args.start or "", args.end or "")
    payload = json.dumps(rows, ensure_ascii=False, indent=2)
    if args.output:
        with open(args.output, "w", encoding="utf-8") as f:
            f.write(payload + "\n")
    else:
        print(payload)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"search_arxiv failed: {exc}", file=sys.stderr)
        raise SystemExit(1)
