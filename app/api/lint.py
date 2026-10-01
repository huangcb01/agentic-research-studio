"""知识库体检 API：运行 lint / 查看问题 / 忽略。"""

from __future__ import annotations

from fastapi import APIRouter

from app.agents import lint
from app.core import db, tasks

router = APIRouter()


@router.get("/issues")
def issues(status: str = "open", limit: int = 200):
    if status == "all":
        rows = db.q("SELECT * FROM lint_issues ORDER BY ts DESC LIMIT ?", (limit,))
    else:
        rows = db.q("SELECT * FROM lint_issues WHERE status=? ORDER BY ts DESC LIMIT ?", (status, limit))
    return {"issues": [dict(r) for r in rows]}


@router.post("/run")
def run():
    jid = tasks.submit("lint", lint.run, agent="lint")
    return {"job_id": jid, "status": "processing"}


@router.post("/issues/{iid}/ignore")
def ignore(iid: str):
    db.x("UPDATE lint_issues SET status='ignored' WHERE id=? AND status='open'", (iid,))
    return {"ok": True}
