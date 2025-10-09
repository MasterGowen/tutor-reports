from __future__ import annotations

from typing import Callable

from apscheduler.schedulers.blocking import BlockingScheduler
from apscheduler.triggers.cron import CronTrigger
from loguru import logger

from tutor_reports.config import AppConfig

__all__ = ["run_scheduler"]


def run_scheduler(config: AppConfig, job: Callable[[], None]) -> None:
    """
    Запускает APScheduler с cron-триггером, который выполняет переданную функцию job.
    """
    trigger = CronTrigger(
        day_of_week=config.scheduler.day_of_week,
        hour=config.scheduler.hour,
        minute=config.scheduler.minute,
        timezone=config.scheduler.timezone,
    )
    scheduler = BlockingScheduler(timezone=config.scheduler.timezone)
    scheduler.add_job(
        job, trigger=trigger, name="tutor-reports", max_instances=1, coalesce=True
    )
    logger.info(
        "Scheduler started",
        cron=f"{config.scheduler.day_of_week} {config.scheduler.hour}:{config.scheduler.minute:02d}",
        timezone=config.scheduler.timezone,
    )
    try:
        scheduler.start()
    except (KeyboardInterrupt, SystemExit):
        logger.info("Scheduler stopped by user")
        scheduler.shutdown(wait=False)
