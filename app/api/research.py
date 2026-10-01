"""Deep Research API：发起研究任务（后台 job）/ 查询状态与报告。"""

from __future__ import annotations

import logging

from fastapi import APIRouter, HTTPException

from app.agents import research
from app.core import db, tasks

log = logging.getLogger("kb.api.research")
router = APIRouter()


def _worker(run_id: str, job_id: str = "") -> None:
    try:
        research.run_research(run_id, job_id=job_id)
    except Exception as e:
        research.mark_failed(run_id, str(e))
        log.exception("research run %s failed", run_id)
        raise


@router.post("")
def start(body: dict):
    question = (body.get("question") or "").strip()
    if not question:
        raise HTTPException(400, "question required")
    run_id = research.start(question)
    jid = tasks.submit("research", _worker, run_id, agent="research")
    return {"run_id": run_id, "job_id": jid, "status": "processing"}


@router.get("")
def list_runs(limit: int = 20):
    rows = db.q("SELECT * FROM research_runs ORDER BY created_at DESC LIMIT ?", (limit,))
    for r in rows:
        r["log"] = (r.get("log") or "")[-800:]
    return {"runs": rows}


@router.get("/{run_id}")
def get_run(run_id: str):
    r = db.one("SELECT * FROM research_runs WHERE id=?", (run_id,))
    if not r:
        raise HTTPException(404, "run not found")
    return r
