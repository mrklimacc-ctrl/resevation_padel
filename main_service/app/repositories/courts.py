"""Репозиторий кортов."""

from __future__ import annotations

import uuid

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Booking, Court
from app.repositories.base import BaseRepository


class CourtsRepository(BaseRepository):
    """Операции чтения/записи таблицы ``courts``."""

    def __init__(self, session: AsyncSession) -> None:
        """Инициализирует репозиторий кортов."""
        super().__init__(session)

    async def list(self, *, active_only: bool = False, for_update: bool = False) -> list[Court]:
        """Возвращает корты, отсортированные по порядку отображения и имени."""
        stmt = select(Court).order_by(Court.sort_order, Court.name)
        if active_only:
            stmt = stmt.where(Court.is_active.is_(True))
        if for_update:
            stmt = stmt.with_for_update()
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def get(self, court_id: uuid.UUID, *, for_update: bool = False) -> Court | None:
        """Ищет корт по id (опционально с блокировкой строки)."""
        stmt = select(Court).where(Court.id == court_id)
        if for_update:
            stmt = stmt.with_for_update()
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_by_name(self, name: str) -> Court | None:
        """Ищет корт по точному названию (для проверки уникальности)."""
        result = await self.session.execute(select(Court).where(Court.name == name))
        return result.scalar_one_or_none()

    async def create(self, court: Court) -> Court:
        """Добавляет новый корт и сбрасывает изменения в БД (flush)."""
        self.session.add(court)
        await self.session.flush()
        return court

    async def count_bookings(self, court_id: uuid.UUID) -> int:
        """Считает все брони корта — защита от удаления корта с историей."""
        result = await self.session.execute(
            select(func.count()).select_from(Booking).where(Booking.court_id == court_id)
        )
        return int(result.scalar_one())

    async def delete(self, court: Court) -> None:
        """Удаляет корт (вызывается только после проверки сервисом)."""
        await self.session.delete(court)
        await self.session.flush()
