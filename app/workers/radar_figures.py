"""Worker：预取论文雷达候选图（下载 PDF → 提取内嵌图像/图注页面）。"""

from __future__ import annotations

import argparse
import logging

from app.workers import base


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    ap = argparse.ArgumentParser(prog="app.workers.radar_figures")
    ap.add_argument("--job-id", required=True)
    ap.add_argument("--rec-id", required=True)
    args = ap.parse_args()

    def run(job_id: str = "") -> dict:
        from app.core import db
        from app.discovery import figures

        row = db.one(
            "SELECT r.id, p.external_id, p.pdf_url, p.title, p.abstract FROM recommendations r JOIN papers p ON p.id=r.paper_id WHERE r.id=?",
            (args.rec_id,),
        )
        if not row:
            raise ValueError("recommendation not found")
        result = figures.extract(row["external_id"], row["pdf_url"], row["id"], job_id=job_id,
                                 title=row["title"], abstract=row["abstract"])
        if result.get("items"):
            base.launch("radar-figure-select", "--rec-id", row["id"], agent="radar-figure-select")
        return result

    base.run_job(args.job_id, run)


if __name__ == "__main__":
    main()
