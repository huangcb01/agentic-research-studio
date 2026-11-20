"""兴趣画像：只基于分类树「论文」子树中的论文来源生成长/短窗口关键词。"""

from __future__ import annotations

import hashlib
import logging
import re
from datetime import UTC, datetime, timedelta

from app.agents.prompts import PROFILE_SUMMARY_SYS
from app.core import db, llm, util

log = logging.getLogger("kb.profile")

STOP = {
    "the", "a", "an", "of", "for", "and", "to", "in", "on", "with", "based", "using",
    "approach", "method", "model", "paper", "we", "our", "is", "are", "this", "that",
    "novel", "proposed", "via", "towards", "study", "analysis", "framework", "systems",
}
FEEDBACK_STOP = STOP | {
    "using", "based", "approach", "propose", "proposed", "results", "demonstrate", "show",
    "data", "task", "tasks", "learning", "training", "performance", "experiments", "evaluation",
    "application", "applications", "system", "systems", "network", "networks", "model", "models",
    "can", "cannot", "does", "more", "when", "which", "their", "used", "new", "one", "two",
    "all", "how", "why", "what", "paper", "study", "from", "into", "with", "and", "the", "this", "that",
}
SCOPE_KEY = "paper-category-v2-abstract-llm"


def _tokens(t: str) -> list[str]:
    return [w for w in re.findall(r"[a-zA-Z]{3,}|[\u4e00-\u9fff]{2,4}", (t or "").lower()) if w not in STOP]


def _top(texts: list[str], n: int) -> list[str]:
    freq: dict[str, int] = {}
    for t in texts:
        for w in _tokens(t):
            freq[w] = freq.get(w, 0) + 1
    return [w for w, _ in sorted(freq.items(), key=lambda x: -x[1])[:n]]


def feedback_terms(title: str, abstract: str = "", limit: int = 5) -> list[str]:
    """从被忽略/拉黑论文中提取少量主题词，避免空 terms 让反馈失效。"""
    title_words = [w for w in _tokens(title) if w not in FEEDBACK_STOP and len(w) >= 3]
    body_words = [w for w in _tokens(abstract) if w not in FEEDBACK_STOP and len(w) >= 4]
    out: list[str] = []
    # 标题词最能代表用户不感兴趣的主题；只有标题词不足时才看摘要。
    for word in (title_words if len(title_words) >= 2 else title_words + body_words):
        if word not in out:
            out.append(word)
        if len(out) >= limit:
            break
    return out


def _paper_scope() -> tuple[set[str], set[str]]:
    """取分类树中「论文」及其子树的论文来源范围。"""
    roots = {r["id"] for r in db.q("SELECT id FROM categories WHERE name=?", ("论文",))}
    if not roots:
        return set(), set()
    cids = set(roots)
    work = list(roots)
    while work:
        parent = work.pop()
        for row in db.q("SELECT id FROM categories WHERE parent_id=?", (parent,)):
            if row["id"] not in cids:
                cids.add(row["id"])
                work.append(row["id"])
    marks = ",".join("?" * len(cids))
    args = tuple(cids)
    source_ids = {r["item_id"] for r in db.q(
        f"SELECT item_id FROM category_items WHERE category_id IN ({marks}) AND item_kind='source'", args
    )}
    # 只接受论文来源；分类树中的附件、教材、录音和笔记不进入兴趣画像。
    if source_ids:
        marks2 = ",".join("?" * len(source_ids))
        source_ids = {r["id"] for r in db.q(
            f"SELECT id FROM sources WHERE id IN ({marks2}) AND type='paper'", tuple(source_ids)
        )}
    return source_ids, set()


def _paper_documents() -> list[dict]:
    source_ids, _ = _paper_scope()
    if not source_ids:
        return []
    marks = ",".join("?" * len(source_ids))
    return db.q(
        "SELECT s.id, s.title, COALESCE(p.abstract, '') AS abstract, s.created_at "
        f"FROM sources s LEFT JOIN papers p ON p.external_id=s.external_id WHERE s.id IN ({marks}) AND s.type='paper' ORDER BY s.created_at DESC",
        tuple(source_ids),
    )


def _scope_key(docs: list[dict]) -> str:
    raw = "\n".join(f"{d.get('id','')}|{d.get('title','')}|{d.get('abstract','')}" for d in docs)
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]
    return f"{SCOPE_KEY}:{digest}"


def _llm_summary(docs: list[dict]) -> tuple[list[str], str]:
    if not docs:
        return [], ""
    # 控制画像生成成本；候选论文池仍完整参与雷达打分，画像只取最近的最多 60 篇论文摘要。
    lines = []
    for i, doc in enumerate(docs[:60], 1):
        lines.append(f"PAPER {i}\nTITLE: {doc.get('title','')}\nABSTRACT: {(doc.get('abstract') or '')[:1600]}")
    try:
        res = llm.get_cheap().chat(
            [{"role": "system", "content": PROFILE_SUMMARY_SYS}, {"role": "user", "content": "\n\n".join(lines)}],
            temperature=0.1,
            max_tokens=2048,
        )
        data = util.jloads(res.content or "{}", {})
        if isinstance(data, dict):
            keywords = [str(x).strip().lower() for x in data.get("keywords", []) if str(x).strip()]
            summary = str(data.get("summary") or "").strip()
            if keywords or summary:
                return keywords[:20], summary[:2000]
    except Exception as e:
        log.debug("profile summary degraded to deterministic keywords: %s", e)
    return [], ""


def _merge_keywords(primary: list[str], fallback: list[str], limit: int) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for word in primary + fallback:
        word = word.strip().lower()
        if word and word not in seen:
            seen.add(word)
            out.append(word)
        if len(out) >= limit:
            break
    return out


def build_profile() -> dict:
    docs = _paper_documents()
    scope_key = _scope_key(docs)
    row = db.one("SELECT pinned, version, scope_key FROM interest_profile WHERE id='long'")
    if row and row.get("scope_key") == scope_key:
        return get()
    llm_keywords, summary = _llm_summary(docs)
    fallback_long = _top([f"{d.get('title','')}\n{d.get('abstract','')}" for d in docs], 40)
    cutoff = (datetime.now(UTC) - timedelta(days=14)).isoformat(timespec="seconds")
    recent_docs = [d for d in docs if str(d.get("created_at") or "") >= cutoff]
    fallback_short = _top([f"{d.get('title','')}\n{d.get('abstract','')}" for d in recent_docs], 20)
    long_kw, short_kw = _merge_keywords(llm_keywords, fallback_long, 40), fallback_short
    pinned = util.jloads(row["pinned"], []) if row else []
    ver = (row["version"] if row else 0) + 1
    db.x(
        "INSERT OR REPLACE INTO interest_profile(id, keywords, pinned, vector_path, version, updated_at, scope_key, summary) VALUES (?,?,?,?,?,?,?,?)",
        ("long", util.dumps(long_kw), util.dumps(pinned), "", ver, util.utcnow(), scope_key, summary),
    )
    db.x(
        "INSERT OR REPLACE INTO interest_profile(id, keywords, pinned, vector_path, version, updated_at, scope_key, summary) VALUES (?,?,?,?,?,?,?,?)",
        ("short", util.dumps(short_kw), "[]", "", ver, util.utcnow(), scope_key, ""),
    )
    return get()


def get() -> dict:
    long = db.one("SELECT * FROM interest_profile WHERE id='long'") or {}
    current_key = _scope_key(_paper_documents())
    if long and long.get("scope_key", "") != current_key:
        # 兼容已有库：旧版本的全库画像不能继续展示，首次读取时自动按新范围重建。
        return build_profile()
    short = db.one("SELECT * FROM interest_profile WHERE id='short'") or {}
    blacklist: set[str] = set()
    avoid: set[str] = set()
    # 雷达推荐在用户点击反馈时通常尚未入库，因此反馈范围不能依赖「论文」分类来源。
    feedback_rows = db.q(
        "SELECT r.status, r.feedback, p.title, p.abstract FROM recommendations r JOIN papers p ON p.id=r.paper_id "
        "WHERE r.status IN ('blacklisted','ignored')"
    )
    for r in feedback_rows:
        d = util.jloads(r["feedback"], {})
        terms = d.get("terms", []) if isinstance(d, dict) else []
        terms = terms or feedback_terms(r.get("title") or "", r.get("abstract") or "")
        if r.get("status") == "blacklisted":
            blacklist.update(terms)
        else:
            avoid.update(terms)
    return {
        "keywords": util.jloads(long.get("keywords"), []),
        "short": util.jloads(short.get("keywords"), []),
        "pinned": util.jloads(long.get("pinned"), []),
        "blacklist": sorted(blacklist),
        "avoid": sorted(avoid),
        "version": long.get("version", 0),
        "paper_sources": len(_paper_documents()),
        "summary": long.get("summary", ""),
    }


def set_pinned(terms: list[str]) -> None:
    long = db.one("SELECT * FROM interest_profile WHERE id='long'")
    if not long:
        db.x("INSERT INTO interest_profile(id, keywords, pinned, vector_path, version, updated_at, scope_key) VALUES (?,?,?,?,?,?,?)",
             ("long", "[]", util.dumps(terms), "", 0, util.utcnow(), SCOPE_KEY))
    else:
        db.x("UPDATE interest_profile SET pinned=?, version=version+1, updated_at=? WHERE id='long'",
             (util.dumps(terms), util.utcnow()))


def drift() -> dict:
    """短窗 vs 长窗关键词漂移（供周报 / 下一轮雷达）。"""
    g = get()
    long_set, short_set = set(g["keywords"]), set(g["short"])
    return {"rising": sorted(short_set - long_set)[:10], "stable": sorted(short_set & long_set)[:10]}
