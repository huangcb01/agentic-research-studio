"""兴趣画像：长/短窗口关键词（长窗含「记住」的推荐）+ 固定(pinned) + 黑名单(来自反馈)。"""

from __future__ import annotations

import re

from app.core import db, util

STOP = {
    "the", "a", "an", "of", "for", "and", "to", "in", "on", "with", "based", "using",
    "approach", "method", "model", "paper", "we", "our", "is", "are", "this", "that",
    "novel", "proposed", "via", "towards", "study", "analysis", "framework", "systems",
}


def _tokens(t: str) -> list[str]:
    return [w for w in re.findall(r"[a-zA-Z]{3,}|[\u4e00-\u9fff]{2,4}", (t or "").lower()) if w not in STOP]


def _top(texts: list[str], n: int) -> list[str]:
    freq: dict[str, int] = {}
    for t in texts:
        for w in _tokens(t):
            freq[w] = freq.get(w, 0) + 1
    return [w for w, _ in sorted(freq.items(), key=lambda x: -x[1])[:n]]


def build_profile() -> dict:
    source_titles = [r["title"] for r in db.q("SELECT title FROM sources")]
    # 「记住」(noted) 的推荐也进入长窗关键词池——这是反馈闭环对打分的实际影响面。
    # 已入库的同名来源只计一次，避免双重加权。
    noted = [
        r["title"]
        for r in db.q(
            "SELECT DISTINCT p.title FROM recommendations r JOIN papers p ON p.id = r.paper_id "
            "WHERE r.status = 'noted' AND p.title != ''"
        )
        if r["title"] not in set(source_titles)
    ]
    all_titles = [r["title"] for r in db.q("SELECT title FROM notes")] + source_titles + noted
    recent = [r["title"] for r in db.q("SELECT title FROM notes WHERE updated_at >= datetime('now','-14 day')")]
    long_kw, short_kw = _top(all_titles, 40), _top(recent, 20)
    row = db.one("SELECT pinned, version FROM interest_profile WHERE id='long'")
    pinned = util.jloads(row["pinned"], []) if row else []
    ver = (row["version"] if row else 0) + 1
    db.x(
        "INSERT OR REPLACE INTO interest_profile(id, keywords, pinned, vector_path, version, updated_at) VALUES (?,?,?,?,?,?)",
        ("long", util.dumps(long_kw), util.dumps(pinned), "", ver, util.utcnow()),
    )
    db.x(
        "INSERT OR REPLACE INTO interest_profile(id, keywords, pinned, vector_path, version, updated_at) VALUES (?,?,?,?,?,?)",
        ("short", util.dumps(short_kw), "[]", "", ver, util.utcnow()),
    )
    return get()


def get() -> dict:
    long = db.one("SELECT * FROM interest_profile WHERE id='long'") or {}
    short = db.one("SELECT * FROM interest_profile WHERE id='short'") or {}
    blacklist: set[str] = set()
    for r in db.q("SELECT feedback FROM recommendations WHERE status IN ('blacklisted','ignored')"):
        d = util.jloads(r["feedback"], {})
        blacklist.update(d.get("terms", []) if isinstance(d, dict) else [])
    return {
        "keywords": util.jloads(long.get("keywords"), []),
        "short": util.jloads(short.get("keywords"), []),
        "pinned": util.jloads(long.get("pinned"), []),
        "blacklist": sorted(blacklist),
        "version": long.get("version", 0),
    }


def set_pinned(terms: list[str]) -> None:
    long = db.one("SELECT * FROM interest_profile WHERE id='long'")
    if not long:
        db.x("INSERT INTO interest_profile(id, keywords, pinned, vector_path, version, updated_at) VALUES (?,?,?,?,?,?)",
             ("long", "[]", util.dumps(terms), "", 0, util.utcnow()))
    else:
        db.x("UPDATE interest_profile SET pinned=?, version=version+1, updated_at=? WHERE id='long'",
             (util.dumps(terms), util.utcnow()))


def drift() -> dict:
    """短窗 vs 长窗关键词漂移（供周报 / 下一轮雷达）。"""
    g = get()
    long_set, short_set = set(g["keywords"]), set(g["short"])
    return {"rising": sorted(short_set - long_set)[:10], "stable": sorted(short_set & long_set)[:10]}
