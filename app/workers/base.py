"""Worker 公共基座：launch（创建 jobs 行 + 拉起 detached 子进程）与 run_job（状态机）。"""

from __future__ import annotations

import argparse
import json
import logging
import os
import subprocess
import sys
import traceback
import uuid
from pathlib import Path

from app.core import db, paths

log = logging.getLogger("kb.worker")


def repo_root() -> Path:
    """app/workers/base.py → 仓库根（-m app.workers.* 与 .env 加载都要求 cwd=仓库根）。"""
    return Path(__file__).resolve().parents[2]


def launch(kind: str, *extra_args: str, agent: str = "") -> str:
    """创建 jobs 行（queued）并拉起 detached worker 子进程；返回 job_id。

    kind 对应模块名 app/workers/<kind>.py（连字符映射为下划线，如 version-check）。
    """
    job_id = uuid.uuid4().hex[:12]
    db.x(
        "INSERT INTO jobs(id, kind, agent, status, progress, log, created_at) VALUES (?,?,?,?,0,'',?)",
        (job_id, kind, agent, "queued", db.utcnow()),
    )
    log_path = paths.data_dir() / "workers" / f"{job_id}.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    cmd = [sys.executable, "-m", f"app.workers.{kind.replace('-', '_')}", "--job-id", job_id, *extra_args]
    with open(log_path, "ab") as lf:
        subprocess.Popen(
            cmd,
            cwd=str(repo_root()),
            env=dict(os.environ),
            stdout=lf,
            stderr=subprocess.STDOUT,
            start_new_session=True,
            close_fds=True,
        )
    log.info("worker launched kind=%s job=%s", kind, job_id)
    return job_id


def run_job(job_id: str, fn) -> None:
    """worker 进程内执行 job 体并维护 jobs 状态。fn 签名：fn(job_id: str = "")。"""
    from app.core import tasks

    db.init_db()
    db.x("UPDATE jobs SET status='running' WHERE id=?", (job_id,))
    try:
        result = fn(job_id=job_id)
    except Exception as e:
        log.exception("worker job %s failed", job_id)
        db.x(
            "UPDATE jobs SET status='failed', log=?, finished_at=? WHERE id=?",
            (f"{e}\n{traceback.format_exc(limit=5)}", db.utcnow(), job_id),
        )
        db.close_conn()
        return
    if isinstance(result, dict) and result:
        try:
            tasks.set_progress(job_id, 1.0, "RESULT: " + json.dumps(result, ensure_ascii=False, default=str))
        except (TypeError, ValueError):
            tasks.set_progress(job_id, 1.0)
    else:
        tasks.set_progress(job_id, 1.0)
    db.x("UPDATE jobs SET status='done', progress=1, finished_at=? WHERE id=?", (db.utcnow(), job_id))
    db.close_conn()


def parse_common_args(prog: str) -> argparse.Namespace:
    ap = argparse.ArgumentParser(prog=f"app.workers.{prog}")
    ap.add_argument("--job-id", required=True)
    return ap.parse_args()
