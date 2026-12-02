"""Репозиторий плана открытия рабочих дней."""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import BookingDayOpening
from app.repositories.base import BaseRepository


class DayOpeningsRepository(BaseRepository):
    """Чтение и изменение таблицы ``booking_day_openings``."""

    def __init__(self, session: AsyncSession) -> None:
        """Инициализирует репозиторий открытий."""
        super().__init__(session)

    async def get_by_date(self, business_date: date, *, for_update: bool = False) -> BookingDayOpening | None:
        """Возвращает план открытия конкретного дня."""
        stmt = select(BookingDayOpening).where(BookingDayOpening.business_date == business_date)
        if for_update:
            stmt = stmt.with_for_update()
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def list_range(self, date_from: date, date_to: date) -> list[BookingDayOpening]:
        """Возвращает планы открытия за диапазон дат."""
        stmt = (
            select(BookingDayOpening)
            .where(
                BookingDayOpening.business_date >= date_from,
                BookingDayOpening.business_date <= date_to,
            )
            .order_by(BookingDayOpening.business_date)
        )
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def create(self, opening: BookingDayOpening) -> BookingDayOpening:
        """Добавляет план открытия."""
        self.session.add(opening)
        await self.session.flush()
        return opening

    async def open_due(self, now: datetime) -> list[BookingDayOpening]:
        """Открывает все дни, у которых наступило плановое время.

        Идемпотентно: повторный вызов ничего не вернёт. Условие по is_open
        не даёт открыть день повторно после ручного закрытия админом.
        """
        stmt = (
            update(BookingDayOpening)
            .where(
                BookingDayOpening.is_open.is_(False),
                BookingDayOpening.opens_at <= now,
            )
            .values(is_open=True, opened_at=now, updated_at=now)
            .returning(BookingDayOpening)
        )
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def set_open(
        self,
        opening: BookingDayOpening,
        *,
        is_open: bool,
        now: datetime,
        closed_by_id=None,
        mode=None,
    ) -> BookingDayOpening:
        """Ручное открытие/закрытие дня администратором."""
        values: dict = {"is_open": is_open, "updated_at": now}
        if is_open:
            values.update(opened_at=now, closed_at=None, closed_by_id=None)
            if opening.opens_at > now:
                # Открываем раньше плана — фиксируем фактическое время.
                values["opens_at"] = now
        else:
            values.update(closed_at=now, closed_by_id=closed_by_id)
        if mode is not None:
            values["mode"] = mode
        for key, value in values.items():
            setattr(opening, key, value)
        await self.session.flush()
        return opening
