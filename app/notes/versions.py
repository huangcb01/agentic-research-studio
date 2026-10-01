"""笔记版本管理（每次保存 / 再生成 / 合并各记一版，actor=ai|user|merge）。"""

from __future__ import annotations

import difflib

from app.core import db, util


def save_version(note_id: str, content: str, actor: str) -> int:
    row = db.one("SELECT COALESCE(MAX(rev),0) AS m FROM note_versions WHERE note_id=?", (note_id,))
    rev = (row["m"] if row else 0) + 1
    db.x(
        "INSERT INTO note_versions(id, note_id, rev, content, actor, ts) VALUES (?,?,?,?,?,?)",
        (util.new_id("v_"), note_id, rev, content, actor, db.utcnow()),
    )
    return rev


def list_versions(note_id: str) -> list[dict]:
    return db.q(
        "SELECT id, rev, actor, ts, length(content) AS len FROM note_versions WHERE note_id=? ORDER BY rev",
        (note_id,),
    )


def get_version(note_id: str, rev: int) -> dict | None:
    return db.one("SELECT * FROM note_versions WHERE note_id=? AND rev=?", (note_id, rev))


def diff(a: str, b: str) -> str:
    return "\n".join(
        difflib.unified_diff(a.splitlines(), b.splitlines(), fromfile="a", tofile="b", lineterm="")
    )
