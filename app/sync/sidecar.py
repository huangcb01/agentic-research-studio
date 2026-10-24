"""来源元数据 sidecar：写入同步目录 state/sources/，供从机空库经 rebuild-index 重建 sources 表。"""
from __future__ import annotations

import json

from app.core import paths

_FIELDS = ("id", "type", "title", "authors", "external_id", "dedup_key", "url", "created_at", "meta")


def _dir():
    d = paths.state_dir() / "sources"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _deleted_dir():
    d = paths.state_dir() / "sources-deleted"
    d.mkdir(parents=True, exist_ok=True)
    return d


def write_source(row: dict, filename: str, raw_path: str, sha256: str = "") -> None:
    payload = {k: row.get(k, "") for k in _FIELDS}
    payload["filename"] = filename
    payload["raw_path"] = raw_path
    payload["sha256"] = sha256
    p = _dir() / f"{row['id']}.json"
    _deleted_dir().joinpath(f"{row['id']}.json").unlink(missing_ok=True)
    tmp = p.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(p)


def delete_source(source_id: str) -> None:
    p = _dir() / f"{source_id}.json"
    p.unlink(missing_ok=True)
    tomb = _deleted_dir() / f"{source_id}.json"
    tomb.write_text(json.dumps({"id": source_id}, ensure_ascii=False), encoding="utf-8")


def deleted_ids() -> set[str]:
    return {p.stem for p in _deleted_dir().glob("*.json")}


def load_all() -> list[dict]:
    out = []
    deleted = deleted_ids()
    for p in sorted(_dir().glob("*.json")):
        try:
            row = json.loads(p.read_text(encoding="utf-8"))
            if row.get("id") not in deleted:
                out.append(row)
        except Exception:
            continue
    return out
