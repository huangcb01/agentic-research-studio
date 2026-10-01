"""Knowledge Compilation API：编译分类为 Wiki 页（只读派生物，可重新生成）。"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException

from app.agents import compile as compilation
from app.core import tasks

router = APIRouter()


@router.get("/{category_id}")
def get(category_id: str):
    row = compilation.get(category_id)
    if not row:
        raise HTTPException(404, "not compiled yet")
    return {"category_id": category_id, "rev": row["rev"], "md": row["md"], "ts": row["ts"]}


@router.post("/{category_id}")
def regen(category_id: str):
    from app.core import db

    if not db.one("SELECT id FROM categories WHERE id=?", (category_id,)):
        raise HTTPException(404, "category not found")
    jid = tasks.submit("compile", compilation.compile_category, category_id, agent="compile")
    return {"job_id": jid, "status": "processing"}
