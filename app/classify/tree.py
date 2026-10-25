"""自动层级分类：增量归类 + 冷启动聚类命名 + 用户反馈闭环。

- 每个来源/笔记入库时归类到现有主题，或新建主题。
- 用户可移动/重命名/合并/锁定；反馈写入 classification_feedback，用于后续命名与打分。
"""

from __future__ import annotations

import json
import logging
import re

from app.agents.prompts import CLASSIFY_ASSIGN_SYS, CLASSIFY_NAME_SYS
from app.core import db, llm, util

log = logging.getLogger("kb.classify")


def _slug(name: str) -> str:
    s = re.sub(r"[^\w\u4e00-\u9fff]+", "-", name.strip()).strip("-").lower()
    return s or "cat"


def create_category(name: str, parent_id: str = "", description: str = "") -> str:
    cid = util.new_id("c_")
    db.x(
        "INSERT INTO categories(id, parent_id, name, slug, description, confidence, user_locked, ts) VALUES (?,?,?,?,?,0.6,0,?)",
        (cid, parent_id, name, _slug(name), description, util.utcnow()),
    )
    return cid


def _item_text(item_kind: str, item_id: str) -> str:
    if item_kind == "source":
        r = db.one("SELECT title, authors FROM sources WHERE id=?", (item_id,))
        return f"{r['title']} {r['authors']}" if r else item_id
    r = db.one("SELECT title FROM notes WHERE id=?", (item_id,))
    return r["title"] if r else item_id


def _name_for(samples: list[str]) -> str:
    samples = [s for s in samples if s][:8]
    fallback = samples[0][:24] if samples else "未分类"
    try:
        res = llm.get_cheap().chat(
            [
                {"role": "system", "content": CLASSIFY_NAME_SYS},
                {"role": "user", "content": json.dumps({"clusters": [{"samples": samples}]}, ensure_ascii=False)},
            ],
            temperature=0.2,
        )
        data = util.jloads(res.content, {})
        names = data.get("names") or []
        if names and names[0].strip():
            return names[0].strip()[:40]
    except Exception as e:
        log.debug("LLM cluster naming failed, using fallback: %s", e)
    return fallback


def _assign(item_kind: str, item_id: str, cat_id: str, origin: str) -> None:
    db.x(
        "INSERT OR REPLACE INTO category_items(category_id, item_kind, item_id, score, origin) VALUES (?,?,?,?,?)",
        (cat_id, item_kind, item_id, 0.7, origin),
    )


UNCATEGORIZED = "待分类"  # LLM 不可用时的固定兜底桶：网关故障期间入库统一落这里，避免每次各建一类（雪崩）


def _fallback_bucket(source_id: str, note_id: str) -> str:
    """LLM 失败兜底：按名字 find-or-create 固定「待分类」分类，source/note 均 auto 归属。"""
    row = db.one("SELECT id FROM categories WHERE name=?", (UNCATEGORIZED,))
    if row:
        cid = row["id"]
    else:
        cid = create_category(UNCATEGORIZED)
        db.record_event("agent:classifier", "cat-created", cid, {"name": UNCATEGORIZED, "reason": "llm-unavailable"})
    _assign("source", source_id, cid, "auto")
    if note_id:
        _assign("note", note_id, cid, "auto")
        db.x("UPDATE notes SET category_id=?, updated_at=? WHERE id=?", (cid, util.utcnow(), note_id))
    return cid


def on_ingest(source_id: str, note_id: str) -> str | None:
    cats = db.q("SELECT * FROM categories")
    text = _item_text("source", source_id) or _item_text("note", note_id)

    if not cats:
        name = _name_for([text])
        cid = create_category(name)
        _assign("source", source_id, cid, "auto")
        if note_id:
            _assign("note", note_id, cid, "auto")
            db.x("UPDATE notes SET category_id=?, updated_at=? WHERE id=?", (cid, util.utcnow(), note_id))
        db.record_event("agent:classifier", "cat-created", cid, {"name": name})
        return cid

    candidates = [c["name"] for c in cats]
    target_name: str | None = None
    llm_ok = False
    try:
        res = llm.get_cheap().chat(
            [
                {"role": "system", "content": CLASSIFY_ASSIGN_SYS},
                {"role": "user", "content": f"TEXT: {text[:300]}\nCANDIDATES: {', '.join(candidates)}"},
            ],
            temperature=0.0,
        )
        data = json.loads(res.content or "")  # 抛异常 / 非 JSON → llm_ok=False
        if isinstance(data, dict):  # 合法 JSON 对象（即使 category 为空）→ llm_ok=True
            llm_ok = True
            cat = data.get("category")
            target_name = cat.strip() if isinstance(cat, str) and cat.strip() else None
    except Exception as e:
        log.debug("LLM classify unavailable, falling back: %s", e)

    if not llm_ok:
        # LLM 网关故障：统一落固定「待分类」桶，不再每次入库新建分类（防雪崩）
        return _fallback_bucket(source_id, note_id)

    if target_name and target_name != "NEW":
        cat = next((c for c in cats if c["name"] == target_name), None)
        if cat is None:  # 名称近似
            cat = next((c for c in cats if c["name"] in target_name or target_name in c["name"]), None)
        if cat:
            _assign("source", source_id, cat["id"], "auto")
            if note_id:
                _assign("note", note_id, cat["id"], "auto")
                db.x("UPDATE notes SET category_id=?, updated_at=? WHERE id=?", (cat["id"], util.utcnow(), note_id))
            return cat["id"]

    # 新建主题
    name = _name_for([text])
    cid = create_category(name)
    _assign("source", source_id, cid, "auto")
    if note_id:
        _assign("note", note_id, cid, "auto")
        db.x("UPDATE notes SET category_id=?, updated_at=? WHERE id=?", (cid, util.utcnow(), note_id))
    db.record_event("agent:classifier", "cat-created", cid, {"name": name})
    return cid


def move_item(item_kind: str, item_id: str, from_cat: str, to_cat: str) -> None:
    # 一条 item 只属于一个分类：无条件清掉它的全部旧行（from_cat 可能未知，
    # 只按 from_cat 删会留下跨分类重复行 → merge 时撞 UNIQUE 约束）
    db.x("DELETE FROM category_items WHERE item_kind=? AND item_id=?", (item_kind, item_id))
    db.x(
        "INSERT OR REPLACE INTO category_items(category_id, item_kind, item_id, score, origin) VALUES (?,?,?,?, 'user')",
        (to_cat, item_kind, item_id, 1.0),
    )
    db.x(
        "INSERT INTO classification_feedback(id, item_kind, item_id, from_cat, to_cat, ts) VALUES (?,?,?,?,?,?)",
        (util.new_id("fb_"), item_kind, item_id, from_cat, to_cat, util.utcnow()),
    )
    if item_kind == "note" and to_cat:
        cat = db.one("SELECT id FROM categories WHERE id=?", (to_cat,))
        if cat:
            db.x("UPDATE notes SET category_id=? WHERE id=?", (to_cat, item_id))
            # 笔记文件 frontmatter 是同步载体（对端 import 与 Web 编辑器都读它）：
            # 只改 DB 会文件/DB 漂移 → 编辑器显示未分类、对端重建时丢归属
            _sync_note_category_file(item_id, to_cat)


def _sync_note_category_file(note_id: str, category_id: str) -> None:
    """笔记分类移动 → 同步笔记文件 frontmatter category + 版本记录 + git commit。

    best-effort：失败不阻塞移动（DB 归属已更新，下次保存会再同步）。
    """
    from app.notes import sections, service, versions

    md = service.read_note(note_id)
    if not md:
        return
    md = sections.set_frontmatter(md, category=category_id)
    service.write_note(note_id, md)
    versions.save_version(note_id, md, "user:category-move")
    try:
        from app.sync import rebuild as sync_rebuild

        sync_rebuild.note_file_sync_hook(note_id, f"note: category -> {category_id}")
    except Exception as e:
        log.warning("note category git commit failed (%s): %s", note_id, e)


def recluster() -> dict:
    """冷启动/重聚类：标题向量贪心聚类 → LLM 命名 → 建主题。admin 可触发。"""
    from app.core.vectors import get_embedder

    items = [
        {"kind": "source", "id": r["id"], "text": f"{r['title']} {r['authors'] or ''}".strip()}
        for r in db.q("SELECT id, title, authors FROM sources")
    ]
    items += [{"kind": "note", "id": r["id"], "text": r["title"]} for r in db.q("SELECT id, title FROM notes")]
    if not items:
        return {"clusters": 0}
    vecs = get_embedder().embed([it["text"] for it in items])

    clusters: list[list[int]] = []
    centers: list[list[float]] = []
    for i, v in enumerate(vecs):
        best, bci = -1.0, -1
        for ci, c in enumerate(centers):
            s = sim_of(v, c)
            if s > best:
                best, bci = s, ci
        if bci >= 0 and best > 0.80:
            clusters[bci].append(i)
            centers[bci] = [a + b for a, b in zip(centers[bci], v, strict=False)]
        else:
            clusters.append([i])
            centers.append(list(v))

    db.x("DELETE FROM category_items WHERE origin='auto'")
    # 清理空壳分类：清完 auto 后没有任何条目且未被用户锁定的旧分类删除（有 user 条目或已锁定的保留）
    db.x("DELETE FROM categories WHERE user_locked=0 AND id NOT IN (SELECT category_id FROM category_items)")
    made = 0
    for cl in clusters:
        name = _name_for([items[i]["text"] for i in cl][:8])
        cid = create_category(name)
        made += 1
        for i in cl:
            it = items[i]
            _assign(it["kind"], it["id"], cid, "auto")
            # 有 user 归属（手动移动过）的笔记不能被打回自动聚类
            if it["kind"] == "note" and not db.one("SELECT 1 FROM category_items WHERE item_kind='note' AND item_id=? AND origin='user'", (it["id"],)):
                db.x("UPDATE notes SET category_id=? WHERE id=?", (cid, it["id"]))
    return {"clusters": made}


def sim_of(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b, strict=False)) / (1e-9 + _norm(a) * _norm(b))


def _norm(v: list[float]) -> float:
    return sum(x * x for x in v) ** 0.5
