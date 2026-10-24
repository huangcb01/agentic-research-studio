"""Worker：周报（库内一周活动 → LLM 综述笔记）。"""

from __future__ import annotations

import logging


def main() -> None:
    from app.workers import base

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    a = base.parse_common_args("weekly")
    from app.agents import report

    base.run_job(a.job_id, report.run_weekly)


if __name__ == "__main__":
    main()
