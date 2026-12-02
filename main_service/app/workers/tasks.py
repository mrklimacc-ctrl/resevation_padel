"""Фоновые задачи Celery основного сервиса."""

from __future__ import annotations

import asyncio
import logging
from collections import defaultdict
from decimal import Decimal
from typing import Awaitable, Callable

from app.database import SessionFactory, dispose_engine
from app.models import Booking, NotificationOutbox
from app.repositories.bookings import BookingsRepository
from app.repositories.day_openings import DayOpeningsRepository
from app.repositories.outbox import NotificationOutboxRepository
from app.services.day_openings import DayOpeningService
from app.services.notifications import NotificationDispatcherService
from app.utils.datetime_utils import now_utc
from app.workers.celery_app import celery_app

logger = logging.getLogger(__name__)


def _run(coro_factory: Callable[[], Awaitable[object]]) -> object:
    """Выполняет корутину в отдельном цикле и закрывает пул соединений.

    Celery-воркер живёт долго, а ``asyncio.run`` создаёт новый event loop
    на каждую задачу. Asyncpg-соединения привязаны к циклу, поэтому пул
    обязательно освобождаем после выполнения.
    """

    async def _wrapper() -> object:
        try:
            return await coro_factory()
        finally:
            await dispose_engine()

    return asyncio.run(_wrapper())


async def _release_expired_holds() -> int:
    """Снимает холды старше TTL и уведомляет пользователей."""
    async with SessionFactory() as session:
        repo = BookingsRepository(session)
        expired = await repo.expire_holds(now_utc())
        if not expired:
            await session.rollback()
            return 0

        grouped: dict = defaultdict(list)
        for row in expired:
            grouped[row.group_id].append(row)
        for group_id, rows in grouped.items():
            first: Booking = rows[0]
            session.add(
                NotificationOutbox(
                    event_type="booking_hold_expired",
                    aggregate_id=str(group_id),
                    payload={
                        "group_id": str(group_id),
                        "court_id": str(first.court_id),
                        "business_date": first.business_date.isoformat(),
                        "user": {
                            "id": str(first.user_id) if first.user_id else None,
                            "name": first.user_name,
                            "email": first.user_email,
                            # ИЗМЕНЕНО: прежнее событие истечения холда не включало Telegram ID.
                            "telegram_chat_id": first.user_telegram_chat_id,
                        },
                        "slots": [row.slot_start.isoformat() for row in rows],
                    },
                )
            )
        await session.commit()
        logger.info("Снято просроченных холдов: %s (групп: %s)", len(expired), len(grouped))
        return len(expired)


@celery_app.task(name="main.release_expired_holds")
def release_expired_holds() -> int:
    """Celery-обёртка задачи снятия просроченных холдов."""
    return _run(_release_expired_holds)  # type: ignore[return-value]


async def _open_due_days() -> int:
    """Открывает дни по расписанию."""
    async with SessionFactory() as session:
        service = DayOpeningService(session, DayOpeningsRepository(session))
        opened = await service.open_due()
        return len(opened)


@celery_app.task(name="main.open_due_days")
def open_due_days() -> int:
    """Celery-обёртка открытия дней."""
    return _run(_open_due_days)  # type: ignore[return-value]


async def _dispatch_notifications() -> dict[str, int]:
    """Отправляет накопленные уведомления в notification-сервис."""
    async with SessionFactory() as session:
        service = NotificationDispatcherService(session, NotificationOutboxRepository(session))
        return await service.dispatch_batch()


@celery_app.task(name="main.dispatch_notifications")
def dispatch_notifications() -> dict[str, int]:
    """Celery-обёртка отправки уведомлений."""
    return _run(_dispatch_notifications)  # type: ignore[return-value]


async def _create_daily_plan() -> None:
    """Создаёт план открытия дня на границе окна."""
    async with SessionFactory() as session:
        service = DayOpeningService(session, DayOpeningsRepository(session))
        await service.create_daily_plan()


@celery_app.task(name="main.create_daily_plan")
def create_daily_plan() -> None:
    """Celery-обёртка ежедневного планирования."""
    return _run(_create_daily_plan)  # type: ignore[return-value]
