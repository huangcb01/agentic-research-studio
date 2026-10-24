"""Worker：arXiv 已入库来源的新版跟踪。"""

from __future__ import annotations

import logging


def main() -> None:
    from app.workers import base

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    a = base.parse_common_args("version_check")
    from app.discovery import versiontrack

    base.run_job(a.job_id, versiontrack.check_all)


if __name__ == "__main__":
    main()
