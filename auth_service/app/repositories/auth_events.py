"""Репозиторий истории авторизаций."""

from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import AuthEvent
from app.repositories.base import BaseRepository


class AuthEventsRepository(BaseRepository):
    """Запись и чтение истории входов/выходов."""

    def __init__(self, session: AsyncSession) -> None:
        """Инициализирует репозиторий событий."""
        super().__init__(session)

    async def add(self, event: AuthEvent) -> AuthEvent:
        """Добавляет событие авторизации."""
        self.session.add(event)
        await self.session.flush()
        return event

    async def list_for_user(self, user_id: uuid.UUID, *, limit: int = 100) -> list[AuthEvent]:
        """История авторизаций конкретного пользователя."""
        stmt = (
            select(AuthEvent)
            .where(AuthEvent.user_id == user_id)
            .order_by(AuthEvent.created_at.desc())
            .limit(limit)
        )
        result = await self.session.execute(stmt)
        return list(result.scalars().all())
