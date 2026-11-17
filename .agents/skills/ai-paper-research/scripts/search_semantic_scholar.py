#!/usr/bin/env python3
"""Search Semantic Scholar for AI/ML papers and emit normalized JSON."""

from __future__ import annotations

import argparse
import json
import os
import urllib.parse
import urllib.request


FIELDS = "title,authors,abstract,year,venue,publicationTypes,externalIds,openAccessPdf,citationCount,referenceCount"


def search(query: str, limit: int = 25, year: str = "") -> list[dict]:
    params = {"query": query, "limit": min(max(limit, 1), 100), "fields": FIELDS, "fieldsOfStudy": "Computer Science"}
    if year:
        params["year"] = year
    url = "https://api.semanticscholar.org/graph/v1/paper/search?" + urllib.parse.urlencode(params)
    headers = {"User-Agent": "agentic-kb-ai-paper-research/1.0"}
    if os.environ.get("SEMANTIC_SCHOLAR_API_KEY"):
        headers["x-api-key"] = os.environ["SEMANTIC_SCHOLAR_API_KEY"]
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=60) as response:
        data = json.load(response)
    out = []
    for row in data.get("data", []):
        ext = row.get("externalIds") or {}
        pdf = row.get("openAccessPdf") or {}
        out.append({
            "external_id": f"s2:{row.get('paperId', '')}",
            "semantic_scholar_id": row.get("paperId", ""),
            "arxiv_id": ext.get("ArXiv", ""),
            "doi": ext.get("DOI", ""),
            "title": row.get("title", ""),
            "authors": [a.get("name", "") for a in row.get("authors", [])],
            "abstract": row.get("abstract", "") or "",
            "year": row.get("year"),
            "venue": row.get("venue", ""),
            "publication_types": row.get("publicationTypes", []),
            "pdf_url": pdf.get("url", ""),
            "citation_count": row.get("citationCount", 0),
            "reference_count": row.get("referenceCount", 0),
            "source": "semantic_scholar",
        })
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("query")
    ap.add_argument("--limit", type=int, default=25)
    ap.add_argument("--year", help="YYYY or YYYY-YYYY")
    ap.add_argument("--output")
    args = ap.parse_args()
    payload = json.dumps(search(args.query, args.limit, args.year or ""), ensure_ascii=False, indent=2)
    if args.output:
        with open(args.output, "w", encoding="utf-8") as f:
            f.write(payload + "\n")
    else:
        print(payload)


if __name__ == "__main__":
    main()
