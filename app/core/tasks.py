"""In-process background job queue (ThreadPoolExecutor) with DB-backed state."""

from __future__ import annotations

import logging
import traceback
import uuid
from concurrent.futures import ThreadPoolExecutor

from app.core import db

log = logging.getLogger("kb.tasks")
_pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="kbjob")
# 长任务（深度研究等）走独立单槽池，避免长时间占满通用 4 槽池导致短任务饥饿
_long_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="kblong")
_LONG_KINDS = {"research"}


def submit(kind: str, fn, *args, agent: str = "", **kwargs) -> str:
    job_id = uuid.uuid4().hex[:12]
    db.x(
        "INSERT INTO jobs(id, kind, agent, status, progress, log, created_at) VALUES (?,?,?,?,0,'',?)",
        (job_id, kind, agent, "queued", db.utcnow()),
    )
    pool = _long_pool if kind in _LONG_KINDS else _pool
    pool.submit(_run, job_id, fn, args, kwargs)
    return job_id


def _run(job_id: str, fn, args: tuple, kwargs: dict) -> None:
    db.x("UPDATE jobs SET status='running' WHERE id=?", (job_id,))
    try:
        # job_id 以关键字传入：worker 签名为 fn(*业务参数, job_id="")
        fn(*args, job_id=job_id, **kwargs)
        db.x("UPDATE jobs SET status='done', progress=1, finished_at=? WHERE id=?", (db.utcnow(), job_id))
    except Exception as e:
        log.exception("job %s failed", job_id)
        db.x(
            "UPDATE jobs SET status='failed', log=?, finished_at=? WHERE id=?",
            (f"{e}\n{traceback.format_exc(limit=5)}", db.utcnow(), job_id),
        )
    finally:
        db.close_conn()


def set_progress(job_id: str, progress: float, log_line: str = "") -> None:
    if log_line:
        db.x("UPDATE jobs SET log=log || ? WHERE id=?", (f"\n{log_line}", job_id))
    db.x("UPDATE jobs SET progress=? WHERE id=?", (progress, job_id))


def get_job(job_id: str) -> dict | None:
    return db.one("SELECT * FROM jobs WHERE id=?", (job_id,))


def list_jobs(limit: int = 30) -> list[dict]:
    return db.q("SELECT * FROM jobs ORDER BY created_at DESC LIMIT ?", (limit,))


def sweep_stale_jobs() -> int:
    """把重启前遗留的 queued/running job 标为 failed（进程内队列不落盘）。"""
    cur = db.get_conn().execute(
        "UPDATE jobs SET status='failed', log=log || ?, finished_at=? WHERE status IN ('queued','running')",
        ("\n[interrupted by restart]", db.utcnow()),
    )
    db.get_conn().commit()
    return cur.rowcount or 0
