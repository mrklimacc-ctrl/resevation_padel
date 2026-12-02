"""Celery-приложение и расписание фоновых задач основного сервиса."""

from __future__ import annotations

from celery import Celery
from celery.schedules import crontab

from app.config import settings
from app.logging_config import configure_logging

configure_logging("main-worker", settings.log_level)

celery_app = Celery(
    "padel-main",
    broker=settings.celery_broker_url,
    backend=settings.celery_result_backend,
    include=["app.workers.tasks"],
)

celery_app.conf.update(
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    timezone=settings.club_timezone,
    enable_utc=True,
    task_acks_late=True,
    worker_prefetch_multiplier=1,
    broker_connection_retry_on_startup=True,
)

# Расписание: таймеры — в Celery beat (требование ТЗ про тяжёлые/таймерные
# процессы), лёгкие операции выполняются прямо в цикле FastAPI.
celery_app.conf.beat_schedule = {
    "release-expired-holds": {
        "task": "main.release_expired_holds",
        "schedule": float(settings.hold_sweep_interval_seconds),
    },
    "open-due-days": {
        "task": "main.open_due_days",
        "schedule": 60.0,
    },
    "dispatch-notifications": {
        "task": "main.dispatch_notifications",
        "schedule": 10.0,
    },
    "create-daily-plan": {
        "task": "main.create_daily_plan",
        "schedule": crontab(hour=0, minute=5),
    },
}
