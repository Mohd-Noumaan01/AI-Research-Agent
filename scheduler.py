import os
import time
import config
import threading
from datetime import datetime, timezone
from dotenv import load_dotenv
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger

from database import get_last_run_time

# Load environment settings
load_dotenv()

# Read schedule time from .env, default to 09:00
SCHEDULE_HOUR = config.SCHEDULE_HOUR
SCHEDULE_MINUTE = config.SCHEDULE_MINUTE

# Scheduler instance
scheduler = BackgroundScheduler(timezone=config.TIMEZONE)


def scheduled_job():
    """Use the same lock and persistent run lifecycle as manual requests."""
    from main import begin_run, execute_pipeline
    result = begin_run(10, trigger_name="scheduled")
    if result["status"] == "started":
        execute_pipeline(10)


def catch_up_if_missed():
    import runs
    recent = runs.history(1)
    # Completed empty runs count as runs too; never infer execution from topics.
    if not recent or time.time() - recent[0]["started_at"] >= 86400:
        threading.Thread(target=scheduled_job, daemon=True).start()


def schedule_info():
    job = scheduler.get_job("daily_research") if scheduler.running else None
    return {"enabled": config.SCHEDULER_ENABLED, "timezone": config.TIMEZONE,
            "hour": SCHEDULE_HOUR, "minute": SCHEDULE_MINUTE,
            "catch_up_enabled": config.CATCH_UP_ENABLED and config.SCHEDULER_ENABLED,
            "next_run": job.next_run_time.isoformat() if job else None,
            "max_topics": config.MAX_TOPICS}


def start_scheduler():
    """Starts the background scheduler if not already running."""
    if not scheduler.running:
        trigger = CronTrigger(hour=SCHEDULE_HOUR, minute=SCHEDULE_MINUTE, timezone=config.TIMEZONE)
        scheduler.add_job(
            scheduled_job,
            trigger=trigger,
            id="daily_research",
            replace_existing=True,
            misfire_grace_time=3600,
            coalesce=True,
        )
        scheduler.start()
        print(f"[Scheduler] Running daily at {SCHEDULE_HOUR:02d}:{SCHEDULE_MINUTE:02d}")


def stop_scheduler():
    """Shuts down the background scheduler gracefully."""
    if scheduler.running:
        scheduler.shutdown(wait=True)
        print("[Scheduler] Stopped.")
