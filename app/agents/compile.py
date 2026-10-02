"""Knowledge Compilation：把一个分类编译成一页只读 Wiki（可重新生成）。

只读派生物：存 cache DB（compilations 表），不进入同步目录；重新生成即 rev+1。
"""

from __future__ import annotations

from app.agents.prompts import COMPILATION_SYS
from app.core import db, llm, util


def _collect(category_id: str) -> tuple[list[dict], list[dict], list[dict]]:
    """收集分类（含子分类）下的来源、笔记与片段。"""
    cids, work, visited = [category_id], [category_id], {category_id}
    while work:
        cur = work.pop()
        for k in db.q("SELECT id FROM categories WHERE parent_id=?", (cur,)):
            if k["id"] in visited:
                continue
            visited.add(k["id"])
            cids.append(k["id"])
            work.append(k["id"])
    marks = ",".join("?" * len(cids))
    items = db.q(f"SELECT item_kind, item_id FROM category_items WHERE category_id IN ({marks})", tuple(cids))
    sids = [i["item_id"] for i in items if i["item_kind"] == "source"]
    nids = [i["item_id"] for i in items if i["item_kind"] == "note"]
    segs: list[dict] = []
    seen = set()
    for sid in sids:
        for s in db.q("SELECT id, source_id, seq, text FROM segments WHERE source_id=? ORDER BY seq LIMIT 12", (sid,)):
            if s["id"] not in seen:
                segs.append(s)
                seen.add(s["id"])
    # 每条查询用自己的占位符串：sids/nids 数量与 cids 不一致，复用 marks 会占位符绑定报错
    srcs = db.q(f"SELECT id, title FROM sources WHERE id IN ({','.join('?' * len(sids))})", tuple(sids)) if sids else []
    notes = db.q(f"SELECT id, title FROM notes WHERE id IN ({','.join('?' * len(nids))})", tuple(nids)) if nids else []
    return srcs, notes, segs[:40]


def get(category_id: str) -> dict | None:
    return db.one("SELECT * FROM compilations WHERE category_id=?", (category_id,))


def compile_category(category_id: str, job_id: str = "") -> dict:
    from app.core import tasks

    cat = db.one("SELECT * FROM categories WHERE id=?", (category_id,))
    if not cat:
        raise ValueError("unknown category")

    def prog(p: float, msg: str = "") -> None:
        if job_id:
            tasks.set_progress(job_id, p, msg)

    prog(0.2, "收集分类片段")
    srcs, notes, segs = _collect(category_id)
    if not segs:
        md = f"# {cat['name']}\n\n（该分类下还没有可编译的片段内容）\n"
    else:
        body = "\n".join(f"{s['source_id']}#{s['seq']}|{s['text'][:280]}" for s in segs)
        names = ", ".join(s["title"] for s in srcs[:10]) or "（无）"
        user = (
            f"TOPIC: {cat['name']}\nSOURCES: {names}\nNOTES: {len(notes)} 篇\nSEGMENTS:\n{body}"
        )
        res = llm.get_strong().chat(
            [{"role": "system", "content": COMPILATION_SYS}, {"role": "user", "content": user}], temperature=0.3
        )
        md = (res.content or "").strip() or f"# {cat['name']}\n\n（编译失败）\n"

    prog(0.8, "写入编译视图")
    old = get(category_id)
    rev = (old["rev"] if old else 0) + 1
    if old:
        db.x("UPDATE compilations SET rev=?, md=?, ts=? WHERE category_id=?", (rev, md, util.utcnow(), category_id))
    else:
        db.x("INSERT INTO compilations(category_id, rev, md, ts) VALUES (?,?,?,?)", (category_id, rev, md, util.utcnow()))
    db.record_event("agent:compile", "compiled", category_id, {"rev": rev})
    prog(1.0, "完成")
    return {"category_id": category_id, "rev": rev, "segments": len(segs)}
