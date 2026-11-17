"""笔记生成（NOTE_WRITER / SECTION_WRITER）。

关键点：AI 只产出 auto 块内容；落盘通过「外科式改写」（sections.replace_auto）
只替换 auto 块内文本，用户内容逐字节保留。
"""

from __future__ import annotations

from app.agents.prompts import NOTE_WRITER_SYS, SECTION_WRITER_SYS
from app.core import db, llm
from app.notes import anchors, sections

CANON = [k for k, _ in sections.CANONICAL_AUTO]
LABELS = dict(sections.CANONICAL_AUTO)


def _segs_for(source_ids: list[str], cap: int = 40) -> list[dict]:
    rows: list[dict] = []
    for sid in source_ids:
        rows += db.q(
            "SELECT seq, source_id, text FROM segments WHERE source_id=? ORDER BY seq LIMIT 30",
            (sid,),
        )
    return rows[:cap]


def _fmt(segs: list[dict]) -> str:
    return "\n".join(f"SEQ={s['seq']}|SID={s['source_id']}|T={s['text'][:400]}" for s in segs)


def _full_note_bodies(title: str, source_ids: list[str]) -> dict[str, str]:
    segs = _segs_for(source_ids)
    user_msg = f"TITLE: {title}\nSOURCE_IDS: {', '.join(source_ids)}\nSEGMENTS:\n{_fmt(segs) or '（无片段）'}"
    res = llm.get_strong().chat(
        [
            {"role": "system", "content": NOTE_WRITER_SYS},
            {"role": "user", "content": user_msg},
        ],
        temperature=0.3,
        # thinking 模型需预留思考预算：8192 会被 reasoning 耗尽导致正文为 0（A1 验收实证）
        max_tokens=16384,
    )
    # 锚点是笔记可核验性的载体：只保留能命中当前来源片段的模型输出。
    return sections.auto_bodies(anchors.sanitize(res.content or "", source_ids))


def generate_note_md(title: str, source_ids: list[str], existing_md: str | None = None) -> str:
    """生成 / 全量再生成笔记，返回完整 md。已有笔记走外科式改写，用户内容不动。"""
    auto = _full_note_bodies(title, source_ids)
    if existing_md and existing_md.strip():
        md = existing_md
        for k in CANON:
            if auto.get(k, "").strip():
                md = sections.replace_auto(md, k, auto[k])
        md = sections.set_frontmatter(md, title=title, source_ids=source_ids, updated=db.utcnow())
        return md
    return sections.build_note_md(title, source_ids, db.utcnow(), auto)


def regenerate_section_md(md: str, key: str, source_ids: list[str]) -> str:
    """重新生成单个 auto 小节，返回新的完整 md（仅该块变化）。"""
    segs = _segs_for(source_ids)
    user_msg = f"KEY: {key}\nLABEL: {LABELS.get(key, key)}\nSEGMENTS:\n{_fmt(segs) or '（无）'}"
    res = llm.get_strong().chat(
        [
            {"role": "system", "content": SECTION_WRITER_SYS.format(key=key, label=LABELS.get(key, key))},
            {"role": "user", "content": user_msg},
        ],
        temperature=0.3,
        max_tokens=16384,
    )
    return sections.replace_auto(md, key, anchors.sanitize(res.content or "", source_ids))
