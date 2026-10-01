"""后台任务状态查询。"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException

from app.core import tasks

router = APIRouter()


@router.get("")
def list_jobs(limit: int = 30):
    return {"jobs": tasks.list_jobs(limit)}


@router.get("/{job_id}")
def get_job(job_id: str):
    job = tasks.get_job(job_id)
    if not job:
        raise HTTPException(404, "job not found")
    return job
