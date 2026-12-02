"""Репозиторий auth-outbox для уведомлений о регистрации."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import NotificationOutbox, OutboxStatus
from app.repositories.base import BaseRepository


class NotificationOutboxRepository(BaseRepository):
    """Добавляет события регистрации и выбирает их для dispatcher'а."""

    def __init__(self, session: AsyncSession) -> None:
        """Инициализирует репозиторий."""
        super().__init__(session)

    async def add(
        self,
        *,
        event_type: str,
        aggregate_id: str,
        payload: dict,
        scheduled_at: datetime | None = None,
    ) -> NotificationOutbox:
        """Добавляет событие в текущую транзакцию регистрации."""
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
        """Забирает пачку готовых событий с блокировкой от второго dispatcher'а."""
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
        """Помечает событие доставленным в notification-service."""
        await self.session.execute(
            update(NotificationOutbox)
            .where(NotificationOutbox.id == event_id)
            .values(
                status=OutboxStatus.SENT,
                sent_at=now,
                last_error=None,
                updated_at=now,
            )
        )

    async def mark_failed(
        self,
        event_id: uuid.UUID,
        *,
        error: str,
        now: datetime,
        attempts: int,
    ) -> None:
        """Откладывает повтор с экспоненциальной задержкой до одного часа."""
        delay_seconds = min(3600, 10 * (2 ** min(max(attempts, 1), 7)))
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
