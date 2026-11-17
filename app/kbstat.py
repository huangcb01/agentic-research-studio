"""只读状态快照 CLI（Paseo 插件仪表盘 / 外部巡检用）。

用法：
  python -m app.kbstat [--json]                 状态快照（默认输出 JSON）
  python -m app.kbstat search --kind notes|sources --q QUERY [--k 8]
                                                附件源检索（笔记 / 来源，返回完整文本快照）

不依赖 uvicorn：直接读数据目录与 kb.db（迁移幂等，多进程 WAL 安全）。
"""

from __future__ import annotations

import argparse
import json
import urllib.request

from app import __version__
from app.config import settings
from app.core import db, paths


def _service_health() -> dict:
    """探活 uvicorn 服务（若运行中）。失败/未运行返回 {"up": false}。"""
    port = int(__import__("os").environ.get("KB_PORT") or settings.port)
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/healthz", timeout=1.5) as r:
            return {"up": True, "port": port, "health": json.loads(r.read().decode())}
    except Exception:
        return {"up": False, "port": port}


def snapshot() -> dict:
    db.init_db()
    from app.core import llm, tasks
    from app.discovery import digest

    src_by_status = {r["status"]: r["c"] for r in db.q("SELECT status, COUNT(*) c FROM sources GROUP BY status")}
    notes_dir = paths.notes_dir()
    return {
        "version": __version__,
        "llm_mode": "mock" if llm.is_mock_mode() else "api",
        "embed_mode": settings.embed_mode,
        "is_primary": settings.is_primary,
        "data_dir": str(paths.data_dir()),
        "service": _service_health(),
        "counts": {
            "sources": sum(src_by_status.values()),
            "sources_by_status": src_by_status,
            "notes": (db.one("SELECT COUNT(*) c FROM notes") or {}).get("c", 0),
            "segments": (db.one("SELECT COUNT(*) c FROM segments") or {}).get("c", 0),
            "categories": (db.one("SELECT COUNT(*) c FROM categories") or {}).get("c", 0),
            "conflict_files": len([p for p in notes_dir.rglob("*.conflict-*") if p.is_file()]) if notes_dir.exists() else 0,
        },
        "latest_digest": digest.latest(limit=10),
        "recent_events": db.q("SELECT actor, action, target, payload, ts FROM events ORDER BY ts DESC, rowid DESC LIMIT 20"),
        "recent_jobs": tasks.list_jobs(10),
    }


def search_notes(query: str, k: int) -> list[dict]:
    """笔记检索 → 按笔记聚合的完整文本快照（附件源用）。"""
    from app.qa import retrieval

    hits = retrieval.search_notes(query, k=max(k, 8))
    by_note: dict[str, dict] = {}
    for h in hits:
        e = by_note.setdefault(h["note_id"], {"id": h["note_id"], "kind": "note", "title": h["title"], "sections": []})
        if len(e["sections"]) < 3:
            e["sections"].append({"heading": h["heading"], "text": h["text"]})
    items = []
    for e in by_note.values():
        text = "\n\n".join(f"## {s['heading']}\n{s['text']}" for s in e["sections"])
        items.append({**e, "text": text[:4000]})
    return items[:k]


def search_sources(query: str, k: int) -> list[dict]:
    """来源检索 → 按来源聚合（标题 + 命中片段摘录）。"""
    from app.qa import retrieval

    hits = retrieval.search(query, k=max(k, 8))
    by_src: dict[str, dict] = {}
    for h in hits:
        e = by_src.setdefault(h["source_id"], {"id": h["source_id"], "kind": "source", "title": h["source_id"], "segments": []})
        if len(e["segments"]) < 3:
            e["segments"].append(f"[{h.get('heading_path') or f'#{h.get('seq')}'}] {h['text']}")
    for sid, e in by_src.items():
        row = db.one("SELECT title, url FROM sources WHERE id=?", (sid,))
        if row:
            e["title"] = row["title"]
            if row["url"]:
                e["url"] = row["url"]
        e["text"] = "\n\n".join(e["segments"])[:4000]
        del e["segments"]
    return list(by_src.values())[:k]


def main() -> None:
    ap = argparse.ArgumentParser(prog="app.kbstat")
    sub = ap.add_subparsers(dest="cmd")
    sub.add_parser("snapshot", help="状态快照")
    sp = sub.add_parser("search", help="附件源检索")
    sp.add_argument("--kind", required=True, choices=["notes", "sources"])
    sp.add_argument("--q", required=True)
    sp.add_argument("--k", type=int, default=8)
    a = ap.parse_args()

    db.init_db()
    if a.cmd == "search":
        items = search_notes(a.q, a.k) if a.kind == "notes" else search_sources(a.q, a.k)
        print(json.dumps({"items": items}, ensure_ascii=False))
    else:
        print(json.dumps(snapshot(), ensure_ascii=False, indent=1, default=str))


if __name__ == "__main__":
    main()
