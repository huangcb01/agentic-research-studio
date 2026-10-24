"""Worker：每日论文雷达（arXiv/OpenReview/bioRxiv 抓取 → 打分 → Digest）。"""

from __future__ import annotations

import logging


def main() -> None:
    from app.workers import base

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    a = base.parse_common_args("radar")
    from app.discovery import digest

    base.run_job(a.job_id, digest.run)


if __name__ == "__main__":
    main()
