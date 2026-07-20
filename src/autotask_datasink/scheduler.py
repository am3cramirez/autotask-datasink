"""In-process scheduler (APScheduler). Off by default; enabled via ENABLE_SCHEDULER."""

from __future__ import annotations

import logging

from apscheduler.schedulers.blocking import BlockingScheduler
from apscheduler.triggers.cron import CronTrigger

from .config import Settings
from .sync import run_sync

logger = logging.getLogger(__name__)


def run_scheduler(settings: Settings) -> None:
    """Block and run full + incremental syncs on their configured cron schedules."""
    scheduler = BlockingScheduler(timezone="UTC")

    scheduler.add_job(
        lambda: run_sync(settings, full=True),
        CronTrigger.from_crontab(settings.full_sync_cron, timezone="UTC"),
        id="full_sync",
        name="Autotask full sync",
        max_instances=1,
        coalesce=True,
    )
    scheduler.add_job(
        lambda: run_sync(settings, full=False),
        CronTrigger.from_crontab(settings.incremental_sync_cron, timezone="UTC"),
        id="incremental_sync",
        name="Autotask incremental sync",
        max_instances=1,
        coalesce=True,
    )

    logger.info(
        "Scheduler started (full: '%s', incremental: '%s'). Ctrl-C to stop.",
        settings.full_sync_cron,
        settings.incremental_sync_cron,
    )
    try:
        scheduler.start()
    except (KeyboardInterrupt, SystemExit):
        logger.info("Scheduler stopped.")
