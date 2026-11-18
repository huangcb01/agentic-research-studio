"""Worker：用 LLM 异步复核论文雷达主图/方法图标记。"""

from __future__ import annotations

import argparse
import logging

from app.workers import base


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    ap = argparse.ArgumentParser(prog="app.workers.radar_figure_select")
    ap.add_argument("--job-id", required=True)
    ap.add_argument("--rec-id", required=True)
    args = ap.parse_args()

    def run(job_id: str = "") -> dict:
        from app.core import db
        from app.discovery import figures

        row = db.one(
            "SELECT r.id, p.external_id, p.title, p.abstract FROM recommendations r JOIN papers p ON p.id=r.paper_id WHERE r.id=?",
            (args.rec_id,),
        )
        if not row:
            raise ValueError("recommendation not found")
        if job_id:
            from app.core import tasks

            tasks.set_progress(job_id, 0.2, "LLM 复核主图和方法图")
        return figures.select_main(row["external_id"], row["id"], row["title"], row["abstract"])

    base.run_job(args.job_id, run)


if __name__ == "__main__":
    main()
