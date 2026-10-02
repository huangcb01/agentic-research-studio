"""定时任务（仅主节点）：每日雷达 / 周报 / lint / 版本跟踪。"""

from __future__ import annotations

import logging

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger

from app.config import settings

log = logging.getLogger("kb.scheduler")
_s: BackgroundScheduler | None = None


def _radar() -> None:
    from app.core import tasks
    from app.discovery import digest

    tasks.submit("radar", digest.run, agent="radar")


def _weekly() -> None:
    from app.core import tasks

    try:
        from app.agents import report

        tasks.submit("weekly-report", report.run_weekly, agent="report")
    except Exception as e:
        log.warning("weekly report skipped: %s", e)


def _lint() -> None:
    from app.core import tasks

    try:
        from app.agents import lint

        tasks.submit("lint", lint.run, agent="lint")
    except Exception as e:
        log.warning("lint skipped: %s", e)


def _version_check() -> None:
    from app.core import tasks

    try:
        from app.discovery import versiontrack

        tasks.submit("version-check", versiontrack.check_all, agent="versiontrack")
    except Exception as e:
        log.warning("version check skipped: %s", e)


def start() -> BackgroundScheduler | None:
    global _s
    if not settings.is_primary or _s is not None:
        return _s
    # cron 表达式按机器本地时区解释（个人本地工具，设时间符合直觉）
    # 错过补偿：机器休眠/卡顿错过 cron 窗口后 1 小时宽限期内补跑，多次错过合并成一次
    _s = BackgroundScheduler()
    _s.add_job(_radar, CronTrigger.from_crontab(settings.radar_cron), id="radar", replace_existing=True,
               misfire_grace_time=3600, coalesce=True)
    _s.add_job(_weekly, CronTrigger.from_crontab(settings.weekly_cron), id="weekly", replace_existing=True,
               misfire_grace_time=3600, coalesce=True)
    _s.add_job(_lint, CronTrigger.from_crontab(settings.lint_cron), id="lint", replace_existing=True,
               misfire_grace_time=3600, coalesce=True)
    _s.add_job(_version_check, CronTrigger.from_crontab(settings.version_check_cron), id="version-check", replace_existing=True,
               misfire_grace_time=3600, coalesce=True)
    _s.start()
    log.info("scheduler started (primary=%s)", settings.is_primary)
    return _s


def shutdown() -> None:
    global _s
    if _s is not None:
        _s.shutdown(wait=False)
        _s = None
