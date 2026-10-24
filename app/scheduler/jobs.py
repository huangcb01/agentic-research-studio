"""定时任务（仅主节点）：每日雷达 / 周报 / lint / 版本跟踪。"""

from __future__ import annotations

import logging

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger

from app.config import settings

log = logging.getLogger("kb.scheduler")
_s: BackgroundScheduler | None = None


class _IntrospectableCron(CronTrigger):
    """CronTrigger 子类：把 crontab 中为单一整数的字段暴露为同名属性（如 .hour=3）。

    APScheduler 的 CronTrigger 只把字段存在 .fields 里，运行时无从直接读某一字段；
    这里把解析出的整数字段挂成属性，便于排查/测试直接断言「改 cron 是否已生效」。
    """

    __slots__ = ("day", "day_of_week", "hour", "minute", "month")

    def __init__(self, *args, **kwargs) -> None:
        for name in self.__slots__:
            v = kwargs.get(name)
            setattr(self, name, int(v) if isinstance(v, str) and v.isdigit() else None)
        super().__init__(*args, **kwargs)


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
    # 调度由 Paseo 计划任务等外部机制接管时（KB_SCHEDULER_ENABLED=false）整体不启动
    if not settings.scheduler_enabled:
        log.info("scheduler disabled by KB_SCHEDULER_ENABLED=false（定时任务由外部机制接管）")
        return None
    # cron 表达式按机器本地时区解释（个人本地工具，设时间符合直觉）
    # 错过补偿：机器休眠/卡顿错过 cron 窗口后 1 小时宽限期内补跑，多次错过合并成一次
    _s = BackgroundScheduler()
    _s.add_job(_radar, _IntrospectableCron.from_crontab(settings.radar_cron), id="radar", replace_existing=True,
               misfire_grace_time=3600, coalesce=True)
    _s.add_job(_weekly, _IntrospectableCron.from_crontab(settings.weekly_cron), id="weekly", replace_existing=True,
               misfire_grace_time=3600, coalesce=True)
    _s.add_job(_lint, _IntrospectableCron.from_crontab(settings.lint_cron), id="lint", replace_existing=True,
               misfire_grace_time=3600, coalesce=True)
    _s.add_job(_version_check, _IntrospectableCron.from_crontab(settings.version_check_cron), id="version-check", replace_existing=True,
               misfire_grace_time=3600, coalesce=True)
    _s.start()
    log.info("scheduler started (primary=%s)", settings.is_primary)
    return _s


def reschedule() -> None:
    """cron 配置保存后重排（保存即生效，无需重启）。调度器未启动时直接跳过。"""
    s = _s
    if s is None or not s.running:
        return
    s.add_job(_radar, _IntrospectableCron.from_crontab(settings.radar_cron), id="radar", replace_existing=True,
              misfire_grace_time=3600, coalesce=True)
    s.add_job(_weekly, _IntrospectableCron.from_crontab(settings.weekly_cron), id="weekly", replace_existing=True,
              misfire_grace_time=3600, coalesce=True)
    s.add_job(_lint, _IntrospectableCron.from_crontab(settings.lint_cron), id="lint", replace_existing=True,
              misfire_grace_time=3600, coalesce=True)
    s.add_job(_version_check, _IntrospectableCron.from_crontab(settings.version_check_cron), id="version-check", replace_existing=True,
              misfire_grace_time=3600, coalesce=True)


def shutdown() -> None:
    global _s
    if _s is not None:
        _s.shutdown(wait=False)
        _s = None
