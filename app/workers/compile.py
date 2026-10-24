"""Worker：分类编译为 Wiki 页（只读派生物）。

python -m app.workers.compile --job-id J --category-id C
"""

from __future__ import annotations

import argparse
import logging


def main() -> None:
    from app.workers import base

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    ap = argparse.ArgumentParser(prog="app.workers.compile")
    ap.add_argument("--job-id", required=True)
    ap.add_argument("--category-id", required=True)
    a = ap.parse_args()

    from app.agents import compile as compile_agent

    def body(job_id: str = "") -> dict:
        return compile_agent.compile_category(a.category_id, job_id=job_id)

    base.run_job(a.job_id, body)


if __name__ == "__main__":
    main()
