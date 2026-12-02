"""Репозиторий outbox-событий уведомлений."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import NotificationOutbox, OutboxStatus
from app.repositories.base import BaseRepository


class NotificationOutboxRepository(BaseRepository):
    """Добавление событий и выборка неотправленных для воркера."""

    def __init__(self, session: AsyncSession) -> None:
        """Инициализирует outbox-репозиторий."""
        super().__init__(session)

    async def add(
        self,
        *,
        event_type: str,
        aggregate_id: str,
        payload: dict,
        scheduled_at: datetime | None = None,
    ) -> NotificationOutbox:
        """Добавляет событие в outbox (в транзакции бизнес-операции)."""
        event = NotificationOutbox(
            event_type=event_type,
            aggregate_id=aggregate_id,
            payload=payload,
            scheduled_at=scheduled_at or datetime.now(timezone.utc),
        )
        self.session.add(event)
        await self.session.flush()
        return event

    async def fetch_pending(self, *, limit: int = 50) -> list[NotificationOutbox]:
        """Забирает пачку готовых к отправке событий.

        ``FOR UPDATE SKIP LOCKED`` позволяет запускать несколько воркеров
        без дублирования: строки блокируются до коммита транзакции.
        """
        stmt = (
            select(NotificationOutbox)
            .where(
                NotificationOutbox.status == OutboxStatus.PENDING,
                NotificationOutbox.scheduled_at <= datetime.now(timezone.utc),
            )
            .order_by(NotificationOutbox.scheduled_at)
            .limit(limit)
            .with_for_update(skip_locked=True)
        )
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def mark_sent(self, event_id: uuid.UUID, *, now: datetime) -> None:
        """Помечает событие доставленным."""
        await self.session.execute(
            update(NotificationOutbox)
            .where(NotificationOutbox.id == event_id)
            .values(status=OutboxStatus.SENT, sent_at=now, updated_at=now)
        )

    async def mark_failed(
        self,
        event_id: uuid.UUID,
        *,
        error: str,
        now: datetime,
        attempts: int,
    ) -> None:
        """Увеличивает счётчик попыток и откладывает повтор с backoff.

        ИЗМЕНЕНО: раньше после пяти ошибок событие уходило в ``discarded``,
        что нарушало at-least-once. Теперь событие остаётся ``pending`` и
        повторяется с экспоненциальной задержкой до 1 часа.
        """
        # Повышаем степень до 9, чтобы exponential backoff действительно мог
        # достичь документированного максимума в 1 час (10 * 2**9 > 3600).
        delay_seconds = min(3600, 10 * (2 ** min(max(attempts, 1), 9)))
        await self.session.execute(
            update(NotificationOutbox)
            .where(NotificationOutbox.id == event_id)
            .values(
                status=OutboxStatus.PENDING,
                attempts=NotificationOutbox.attempts + 1,
                last_error=error[:2000],
                scheduled_at=now + timedelta(seconds=delay_seconds),
                updated_at=now,
            )
        )

    async def discard(self, event_id: uuid.UUID, *, error: str, now: datetime) -> None:
        """Помечает событие безнадёжным (превышено число попыток)."""
        await self.session.execute(
            update(NotificationOutbox)
            .where(NotificationOutbox.id == event_id)
            .values(status=OutboxStatus.DISCARDED, last_error=error[:2000], updated_at=now)
        )

    async def set_delivery_result(
        self,
        event_id: uuid.UUID,
        *,
        delivered: bool,
        error: str | None,
        now: datetime,
    ) -> NotificationOutbox | None:
        """Фиксирует результат доставки, присланный notification-сервисом."""
        stmt = (
            update(NotificationOutbox)
            .where(NotificationOutbox.id == event_id)
            .values(
                delivered_at=now if delivered else None,
                delivery_error=None if delivered else (error or "unknown")[:2000],
                updated_at=now,
            )
            .returning(NotificationOutbox)
        )
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()
