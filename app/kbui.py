"""UI 数据与动作 CLI（Paseo 插件面板数据源）。

用法：
  python -m app.kbui radar [--limit 30]
  python -m app.kbui qa REC_ID [QUESTION]
  python -m app.kbui feedback REC_ID STATUS
  python -m app.kbui ingest ARXIV_ID
  python -m app.kbui notes [--q QUERY]
  python -m app.kbui note NOTE_ID
  python -m app.kbui jobs [--limit 5]

与 kbstat 同模式：不依赖 uvicorn，直接调 app 模块（与 Web 同一代码路径），
JSON 输出到 stdout；错误到 stderr 并 exit 1。
写门控（KB_MCP_WRITABLE/KB_MCP_TOKEN）由调用方（Paseo 插件 server）负责，
本模块的 ingest 等价于 Web 的 POST /api/sources/arxiv。
"""

from __future__ import annotations

import argparse
import json
import os
import sys

from app.core import db, paths


def _emit(obj: dict) -> None:
    json.dump(obj, sys.stdout, ensure_ascii=False, default=str)
    sys.stdout.write("\n")


def cmd_radar(limit: int) -> dict:
    from app.discovery import digest  # 懒加载：radar/qa/feedback 才需要重导入链

    res = digest.latest(limit=limit)
    # profile 较大且面板用不到，只留 run + items
    return {"run": res.get("run"), "items": res.get("items", [])}


def cmd_qa(rec_id: str, question: str | None) -> dict:
    from app.discovery import digest

    if not question:
        sess = digest.paper_qa_session(rec_id)
        return {"session_id": sess.get("session_id", ""), "messages": sess.get("messages", [])}
    res = digest.ask_paper(rec_id, question)
    sess = digest.paper_qa_session(rec_id)
    return {"session_id": res.get("session_id", ""), "answer": res.get("answer", ""),
            "messages": sess.get("messages", [])}


def cmd_feedback(rec_id: str, status: str) -> dict:
    from app.discovery import digest

    return digest.feedback(rec_id, status)


def cmd_ingest(arxiv_id: str) -> dict:
    from fastapi import HTTPException

    from app.api.sources import add_arxiv

    try:
        return add_arxiv({"arxiv_id": arxiv_id})
    except HTTPException as e:
        raise SystemExit(f"ingest failed: {e.detail}") from e


def cmd_notes(q: str) -> dict:
    """列表 = 一条 SQL（与 Web list_notes 同查询）；不导入 app.api.notes 的重模块链。"""
    from app.core import util
    from app.notes import service

    conds, args = [], []
    if q:
        conds.append("title LIKE ?")
        args.append(f"%{q}%")
    where = (" WHERE " + " AND ".join(conds)) if conds else ""
    rows = db.q(
        f"SELECT id, title, status, created_at, updated_at, source_ids, md_path FROM notes{where} "
        "ORDER BY updated_at DESC LIMIT ?",
        (*args, 200),
    )
    for r in rows:
        r["source_ids"] = util.jloads(r["source_ids"], [])
        r["files"] = service.note_files(r["id"])
    return {"notes": rows}


def cmd_note(note_id: str) -> dict:
    """直读笔记文件 + 解析 frontmatter title（与 Web get_note 同源数据；
    不导入 app.api.notes 的重模块链，服务未运行时也只要 ~1s）。"""
    import re

    if not db.one("SELECT id FROM notes WHERE id=?", (note_id,)):
        raise SystemExit(f"note not found: {note_id}")
    rel = db.one("SELECT md_path FROM notes WHERE id=?", (note_id,))["md_path"]
    p = paths.data_dir() / rel
    md = p.read_text(encoding="utf-8")
    title = note_id
    # 预览剥掉 frontmatter 与 auto 区块标记注释（编辑器里打开的原始文件仍保留）
    if md.startswith("---"):
        end = md.find("\n---", 3)
        if 0 < end < 2000:
            m = re.search(r"^title:\s*(.+?)\s*$", md[:end], flags=re.M)
            if m:
                title = m.group(1).strip("\"'")
            md = md[end + 4 :].lstrip("\n")
    md = re.sub(r"<!--.*?-->\s*", "", md, flags=re.S)
    rel = os.path.relpath(str(p), os.getcwd())
    return {
        "note_id": note_id,
        "title": title,
        "relpath": rel,
        "md": md,
    }


def cmd_jobs(limit: int) -> dict:
    rows = db.q(
        "SELECT id, kind, agent, status, progress, log, created_at FROM jobs "
        "ORDER BY created_at DESC LIMIT ?",
        (limit,),
    )
    for r in rows:
        if isinstance(r.get("log"), str):
            r["log"] = r["log"][-200:]
    return {"jobs": rows}


def main() -> None:
    ap = argparse.ArgumentParser(prog="app.kbui")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("radar")
    p.add_argument("--limit", type=int, default=30)

    p = sub.add_parser("qa")
    p.add_argument("rec_id")
    p.add_argument("question", nargs="?")

    p = sub.add_parser("feedback")
    p.add_argument("rec_id")
    p.add_argument("status")

    p = sub.add_parser("ingest")
    p.add_argument("arxiv_id")

    p = sub.add_parser("notes")
    p.add_argument("--q", default="")

    p = sub.add_parser("note")
    p.add_argument("note_id")

    p = sub.add_parser("jobs")
    p.add_argument("--limit", type=int, default=5)

    args = ap.parse_args()
    db.init_db()
    try:
        if args.cmd == "radar":
            _emit(cmd_radar(args.limit))
        elif args.cmd == "qa":
            _emit(cmd_qa(args.rec_id, args.question))
        elif args.cmd == "feedback":
            _emit(cmd_feedback(args.rec_id, args.status))
        elif args.cmd == "ingest":
            _emit(cmd_ingest(args.arxiv_id))
        elif args.cmd == "notes":
            _emit(cmd_notes(args.q))
        elif args.cmd == "note":
            _emit(cmd_note(args.note_id))
        elif args.cmd == "jobs":
            _emit(cmd_jobs(args.limit))
    except SystemExit:
        raise
    except Exception as e:
        print(f"kbui {args.cmd} failed: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
