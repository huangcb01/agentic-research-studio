"""Worker：知识库体检（死链 / 孤儿 / 空节 / 索引缺失 / 矛盾 / 重复）。"""

from __future__ import annotations

import logging


def main() -> None:
    from app.workers import base

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    a = base.parse_common_args("lint")
    from app.agents import lint

    base.run_job(a.job_id, lint.run)


if __name__ == "__main__":
    main()
