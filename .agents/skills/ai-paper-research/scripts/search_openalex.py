#!/usr/bin/env python3
"""Search AI/ML literature in OpenAlex and emit normalized JSON."""

from __future__ import annotations

import argparse
import json
import urllib.parse
import urllib.request


def search(query: str, per_page: int = 25, from_year: int | None = None, to_year: int | None = None) -> list[dict]:
    filters = []
    if from_year:
        filters.append(f"from_publication_date:{from_year}-01-01")
    if to_year:
        filters.append(f"to_publication_date:{to_year}-12-31")
    params = {"search": query, "per-page": min(max(per_page, 1), 200), "select": "id,doi,title,authorships,publication_year,primary_location,open_access,cited_by_count,topics,referenced_works"}
    if filters:
        params["filter"] = ",".join(filters)
    url = "https://api.openalex.org/works?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={"User-Agent": "agentic-kb-ai-paper-research/1.0"})
    with urllib.request.urlopen(req, timeout=60) as response:
        data = json.load(response)
    out = []
    for row in data.get("results", []):
        loc = row.get("primary_location") or {}
        source = loc.get("source") or {}
        out.append({
            "external_id": row.get("id", ""),
            "openalex_id": row.get("id", ""),
            "doi": row.get("doi", ""),
            "title": row.get("title", ""),
            "authors": [((a.get("author") or {}).get("display_name") or "") for a in row.get("authorships", [])],
            "year": row.get("publication_year"),
            "venue": source.get("display_name", ""),
            "open_access_url": (row.get("open_access") or {}).get("oa_url", "") or loc.get("landing_page_url", ""),
            "cited_by_count": row.get("cited_by_count", 0),
            "topics": [t.get("display_name", "") for t in row.get("topics", [])],
            "referenced_works": row.get("referenced_works", []),
            "source": "openalex",
        })
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("query")
    ap.add_argument("--limit", type=int, default=25)
    ap.add_argument("--from-year", type=int)
    ap.add_argument("--to-year", type=int)
    ap.add_argument("--output")
    args = ap.parse_args()
    payload = json.dumps(search(args.query, args.limit, args.from_year, args.to_year), ensure_ascii=False, indent=2)
    if args.output:
        with open(args.output, "w", encoding="utf-8") as f:
            f.write(payload + "\n")
    else:
        print(payload)


if __name__ == "__main__":
    main()
