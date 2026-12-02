"""Репозиторий аудита действий."""

from __future__ import annotations

from datetime import date

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import AuditLog
from app.repositories.base import BaseRepository


class AuditRepository(BaseRepository):
    """Запись действий администраторов/системы и выборка истории."""

    def __init__(self, session: AsyncSession) -> None:
        """Инициализирует репозиторий аудита."""
        super().__init__(session)

    async def add(self, entry: AuditLog) -> AuditLog:
        """Добавляет запись аудита в текущую транзакцию."""
        self.session.add(entry)
        await self.session.flush()
        return entry

    async def list(
        self,
        *,
        entity_type: str | None = None,
        entity_id: str | None = None,
        date_from: date | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[AuditLog]:
        """Возвращает последние записи аудита с фильтрами."""
        stmt = select(AuditLog).order_by(AuditLog.created_at.desc())
        if entity_type:
            stmt = stmt.where(AuditLog.entity_type == entity_type)
        if entity_id:
            stmt = stmt.where(AuditLog.entity_id == entity_id)
        if date_from:
            stmt = stmt.where(AuditLog.created_at >= date_from)
        stmt = stmt.limit(limit).offset(offset)
        result = await self.session.execute(stmt)
        return list(result.scalars().all())
