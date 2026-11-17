"""行内锚点 `[[@src:SID#SEQ]]` 的解析 / 剥离 / 解析为引用。

锚点是"笔记 → 源片段"的可核验引用载体。检索/嵌入前用 strip 去掉标记文本。
"""

from __future__ import annotations

import re

from app.core import db
from app.core.util import seg_id

ANCHOR_RE = re.compile(r"\[\[@src:([A-Za-z0-9_\-]+)#(\d+)\]\]")
ANCHOR_DECORATED_RE = re.compile(r"`?\[\[@src:([A-Za-z0-9_\-]+)#(\d+)\]\]`?")


def extract(md: str) -> list[dict]:
    """返回 [{'source_id','seq','segment_id'}]，保持出现顺序（去重）。"""
    out, seen = [], set()
    for m in ANCHOR_RE.finditer(md or ""):
        sid, seq = m.group(1), int(m.group(2))
        sid2 = seg_id(sid, seq)
        if sid2 in seen:
            continue
        seen.add(sid2)
        out.append({"source_id": sid, "seq": seq, "segment_id": sid2})
    return out


def strip(md: str) -> str:
    # 锚点常被包成行内代码 `` `[[@src:...]]` ``：装饰反引号与本体一起删，避免留空围栏
    return re.sub(r"`?\[\[@src:[A-Za-z0-9_\-]+#\d+\]\]`?", "", md or "")


def sanitize(md: str, source_ids: list[str]) -> str:
    """保留能够落到当前来源片段的锚点，删除模型幻觉出的来源/段号。"""
    allowed = set(source_ids or [])

    def repl(m: re.Match[str]) -> str:
        sid, raw_seq = m.group(1), m.group(2)
        try:
            seq = int(raw_seq)
        except ValueError:
            return ""
        if sid not in allowed or not db.one("SELECT id FROM segments WHERE source_id=? AND seq=?", (sid, seq)):
            return ""
        return m.group(0)

    return ANCHOR_DECORATED_RE.sub(repl, md or "")


def resolve(md: str) -> list[dict]:
    """把锚点解析为含原文引用的完整引用列表（缺失的片段 quote='' 且 found=False）。"""
    out = []
    for a in extract(md):
        row = db.one("SELECT text, source_id FROM segments WHERE id=?", (a["segment_id"],))
        out.append(
            {
                **a,
                "quote": (row["text"][:200] if row else ""),
                "found": bool(row),
                "source_title": "",
            }
        )
    return out


def sync_anchors(note_id: str, section_id: str, md: str) -> None:
    """把某段 md 中的锚点写入 anchors 表（先清后插，section 级）。"""
    db.x("DELETE FROM anchors WHERE note_id=? AND section_id=?", (note_id, section_id))
    rows = extract(md)
    if not rows:
        return
    from app.core.util import new_id

    db.exec_many(
        "INSERT INTO anchors(id, note_id, section_id, source_id, segment_id, quote) VALUES (?,?,?,?,?,?)",
        [(new_id("a_"), note_id, section_id, r["source_id"], r["segment_id"], "") for r in rows],
    )
