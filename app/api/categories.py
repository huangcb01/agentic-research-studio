"""分类树 API：树查询、增删改、移动/重命名/合并/锁定、反馈记录、重聚类。"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException

from app.classify import tree as classify
from app.core import db, tasks

router = APIRouter()


def _collect_subtree(cid: str) -> set[str]:
    """cid 自身 + 全部子孙分类（树很小，BFS 足够）。"""
    out, work = {cid}, [cid]
    while work:
        cur = work.pop()
        for k in db.q("SELECT id FROM categories WHERE parent_id=?", (cur,)):
            if k["id"] not in out:
                out.add(k["id"])
                work.append(k["id"])
    return out


@router.get("/tree")
def get_tree():
    cats = db.q("SELECT * FROM categories ORDER BY name")
    by_id = {c["id"]: {**c, "children": [], "items": []} for c in cats}
    roots = []
    for c in cats:
        node = by_id[c["id"]]
        (by_id[c["parent_id"]]["children"] if c["parent_id"] in by_id else roots).append(node)
    for c in cats:
        for it in db.q("SELECT item_kind, item_id FROM category_items WHERE category_id=?", (c["id"],)):
            by_id[c["id"]]["items"].append(it)
    return {"tree": roots, "count": len(cats)}


@router.post("")
def create(body: dict):
    name = (body.get("name") or "").strip()
    if not name:
        raise HTTPException(400, "name required")
    cid = classify.create_category(name, body.get("parent_id", ""), body.get("description", ""))
    db.record_event("user", "cat-created", cid, {"name": name})
    return {"id": cid}


@router.post("/items/move")
def move_item(body: dict):
    kind, iid = body.get("item_kind"), body.get("item_id")
    if not kind or not iid or body.get("to_cat") in (None, ""):
        raise HTTPException(400, "item_kind/item_id/to_cat required")
    classify.move_item(kind, iid, body.get("from_cat", ""), body["to_cat"])
    db.record_event("user", "item-moved", iid, {"kind": kind, "to": body["to_cat"]})
    return {"ok": True}


@router.post("/{cid}/rename")
def rename(cid: str, body: dict):
    name = (body.get("name") or "").strip()
    if not name:
        raise HTTPException(400, "name required")
    db.x("UPDATE categories SET name=?, slug=? WHERE id=?", (name, classify._slug(name), cid))
    db.record_event("user", "cat-renamed", cid, {"name": name})
    return {"ok": True}


@router.post("/{cid}/move")
def move(cid: str, body: dict):
    parent = body.get("parent_id", "")
    if parent and parent in _collect_subtree(cid):
        raise HTTPException(400, "不能把分类移到自身或其子孙下")
    db.x("UPDATE categories SET parent_id=? WHERE id=?", (parent, cid))
    return {"ok": True}


@router.post("/{cid}/merge")
def merge(cid: str, body: dict):
    into = body.get("into")
    if not into or into == cid:
        raise HTTPException(400, "invalid into")
    if into in _collect_subtree(cid):
        raise HTTPException(400, "不能合并到自身或其子孙")
    # 目标分类已有同 item 行时（通常是 user 行），删源侧行再搬，
    # 保留目标行 origin（反了会把用户手动归属降级成 auto，recluster 可能打回）
    db.x(
        "DELETE FROM category_items WHERE category_id=? AND EXISTS "
        "(SELECT 1 FROM category_items b WHERE b.category_id=? "
        "AND b.item_kind=category_items.item_kind AND b.item_id=category_items.item_id)",
        (cid, into),
    )
    db.x("UPDATE categories SET parent_id=? WHERE parent_id=?", (into, cid))
    db.x("UPDATE category_items SET category_id=? WHERE category_id=?", (into, cid))
    db.x("UPDATE notes SET category_id=? WHERE category_id=?", (into, cid))
    db.x("DELETE FROM categories WHERE id=?", (cid,))
    db.record_event("user", "cat-merged", into, {"from": cid})
    return {"ok": True, "into": into}


@router.post("/{cid}/lock")
def lock(cid: str, body: dict):
    db.x("UPDATE categories SET user_locked=? WHERE id=?", (1 if body.get("locked") else 0, cid))
    return {"ok": True}


@router.get("/{cid}/items")
def items(cid: str):
    rows = db.q(
        "SELECT ci.item_kind, ci.item_id, ci.origin, s.title AS source_title, n.title AS note_title "
        "FROM category_items ci LEFT JOIN sources s ON ci.item_kind='source' AND s.id=ci.item_id "
        "LEFT JOIN notes n ON ci.item_kind='note' AND n.id=ci.item_id WHERE ci.category_id=?",
        (cid,),
    )
    return {"items": rows}


@router.post("/recluster")
def recluster():
    # 全库 embed + N 次 LLM 命名是长任务 → 后台 job（参照 admin 的 rebuild 端点），前端拿 job_id 轮询进度
    def _run_recluster(**_kw: object) -> dict:
        # tasks 的 worker 统一以 job_id 关键字参数调用；recluster 本身不需要（也不在本轮改动范围）→ 包一层丢弃
        return classify.recluster()

    return {"job_id": tasks.submit("recluster", _run_recluster, agent="recluster"), "status": "processing"}
