#!/usr/bin/env python3
"""Normalize and deduplicate paper records from JSON or JSONL files."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys


def _records(path: str):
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


def _key(row: dict) -> str:
    for key in ("doi", "arxiv_id", "semantic_scholar_id", "openalex_id", "external_id"):
        value = str(row.get(key) or "").strip().lower()
        if value:
            return f"{key}:{value}"
    title = re.sub(r"[^a-z0-9]+", " ", str(row.get("title") or "").lower()).strip()
    return "title:" + hashlib.sha256(title.encode()).hexdigest() if title else "empty:" + hashlib.sha256(json.dumps(row, sort_keys=True).encode()).hexdigest()


def normalize(rows):
    seen: dict[str, dict] = {}
    for row in rows:
        if not isinstance(row, dict) or not str(row.get("title") or "").strip():
            continue
        key = _key(row)
        if key not in seen:
            seen[key] = row
        else:
            # Preserve useful fields when the same work came from multiple sources.
            for k, v in row.items():
                if not seen[key].get(k) and v:
                    seen[key][k] = v
            sources = set(seen[key].get("sources") or [])
            sources.update(x for x in (seen[key].get("source"), row.get("source")) if x)
            if sources:
                seen[key]["sources"] = sorted(sources)
    return list(seen.values())


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("inputs", nargs="+", help="JSON array or JSONL files")
    ap.add_argument("--output")
    args = ap.parse_args()
    rows = normalize(row for path in args.inputs for row in _records(path))
    payload = json.dumps(rows, ensure_ascii=False, indent=2)
    if args.output:
        with open(args.output, "w", encoding="utf-8") as f:
            f.write(payload + "\n")
    else:
        print(payload)


if __name__ == "__main__":
    main()
