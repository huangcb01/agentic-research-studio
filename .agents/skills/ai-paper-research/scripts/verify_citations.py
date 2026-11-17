#!/usr/bin/env python3
"""Check paper record completeness and optionally verify DOI metadata through Crossref."""

from __future__ import annotations

import argparse
import json
import urllib.parse
import urllib.request


def records(path: str):
    text = open(path, encoding="utf-8").read()
    try:
        value = json.loads(text)
        yield from (value if isinstance(value, list) else [value])
        return
    except json.JSONDecodeError:
        pass
    for line in text.splitlines():
        if line.strip():
            yield json.loads(line)


def verify(rows, online: bool = False) -> list[dict]:
    out = []
    for row in rows:
        title = str(row.get("title") or "").strip()
        ids = {k: str(row.get(k) or "").strip() for k in ("doi", "arxiv_id", "semantic_scholar_id", "openalex_id")}
        item = {"title": title, "ids": ids, "issues": []}
        if not title:
            item["issues"].append("missing_title")
        if not any(ids.values()):
            item["issues"].append("missing_stable_identifier")
        doi = ids.get("doi", "").removeprefix("https://doi.org/")
        if online and doi:
            try:
                url = "https://api.crossref.org/works/" + urllib.parse.quote(doi, safe="")
                with urllib.request.urlopen(url, timeout=30) as response:
                    meta = json.load(response).get("message", {})
                cross_title = " ".join((meta.get("title") or [""])[0].split()).lower()
                if cross_title and title.lower() not in cross_title and cross_title not in title.lower():
                    item["issues"].append("doi_title_mismatch")
                item["crossref"] = {"title": cross_title, "published": meta.get("published")}
            except Exception as exc:
                item["issues"].append(f"doi_lookup_failed:{type(exc).__name__}")
        out.append(item)
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("input", help="JSON array or JSONL records")
    ap.add_argument("--online", action="store_true", help="verify DOI metadata through Crossref")
    ap.add_argument("--output")
    args = ap.parse_args()
    payload = json.dumps(verify(records(args.input), args.online), ensure_ascii=False, indent=2)
    if args.output:
        with open(args.output, "w", encoding="utf-8") as f:
            f.write(payload + "\n")
    else:
        print(payload)


if __name__ == "__main__":
    main()
