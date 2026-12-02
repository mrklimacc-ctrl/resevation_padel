"""Открытие рабочих дней для бронирования.

Механика (см. дневник):
* при старте сервиса открываются все дни от сегодняшнего до
  ``today + horizon - 1`` (месяц вперёд) — это восстановление после простоя;
* на «границу» окна (``today + horizon``) создаётся план со случайным
  временем 10:00–19:00 по времени клуба; время фиксируется в БД;
* Celery-задача раз в минуту открывает дни, у которых наступил ``opens_at``;
* админ может открыть/закрыть день вручную.
"""

from __future__ import annotations

import logging
import random
from datetime import date, datetime, timedelta

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.models import BookingDayOpening, OpeningMode
from app.repositories.day_openings import DayOpeningsRepository
from app.services.exceptions import NotFoundError, ValidationError
from app.utils.datetime_utils import club_now, club_today, now_utc

logger = logging.getLogger(__name__)

# Сколько раз пытаться открыть просроченный день при старте.
_BOOTSTRAP_ATTEMPTS = 3


class DayOpeningService:
    """Планирование и открытие дней, ручное управление."""

    def __init__(self, session: AsyncSession, openings_repo: DayOpeningsRepository) -> None:
        """Принимает сессию и репозиторий открытий."""
        self.session = session
        self.openings_repo = openings_repo

    def _random_open_moment(self, today: date) -> datetime:
        """Случайный момент сегодня между 10:00 и 19:00 (время клуба).

        Если выбранный момент уже прошёл — день открывается немедленно,
        чтобы окно не «залипло» из-за позднего старта/простоя.
        """
        tz = settings.club_tz
        start = datetime.combine(today, settings.day_open_random_from, tzinfo=tz)
        end = datetime.combine(today, settings.day_open_random_to, tzinfo=tz)
        total_seconds = max(int((end - start).total_seconds()), 1)
        moment = start + timedelta(seconds=random.randint(0, total_seconds))
        now = now_utc()
        if moment <= now:
            moment = now
        return moment

    async def ensure_window(self) -> None:
        """Гарантирует окно бронирования после старта сервиса.

        Идемпотентно: существующие планы (включая ручные закрытия) не трогаем.
        """
        today = club_today()
        now = now_utc()
        for offset in range(settings.booking_horizon_days):
            business_date = today + timedelta(days=offset)
            existing = await self.openings_repo.get_by_date(business_date)
            if existing is not None:
                continue
            self.openings_repo.session.add(
                BookingDayOpening(
                    business_date=business_date,
                    opens_at=now,
                    is_open=True,
                    opened_at=now,
                    mode=OpeningMode.AUTO,
                )
            )

        edge_date = today + timedelta(days=settings.booking_horizon_days)
        edge = await self.openings_repo.get_by_date(edge_date)
        if edge is None:
            opens_at = self._random_open_moment(today)
            edge = BookingDayOpening(
                business_date=edge_date,
                opens_at=opens_at,
                is_open=opens_at <= now,
                opened_at=now if opens_at <= now else None,
                mode=OpeningMode.AUTO,
            )
            self.session.add(edge)
            logger.info(
                "Создан план открытия граничного дня %s на %s", edge_date, opens_at.isoformat()
            )

        try:
            await self.session.commit()
        except IntegrityError:
            # Параллельный процесс (например, несколько воркеров) уже создал
            # строки — это безопасно, просто откатываемся.
            await self.session.rollback()

    async def create_daily_plan(self) -> None:
        """Ежедневная задача: создаёт план открытия нового дня (today+horizon).

        Вызывается Celery beat в 00:05 по времени клуба. Если план уже есть
        (например, после рестарта) — ничего не делает.
        """
        today = club_today()
        target_date = today + timedelta(days=settings.booking_horizon_days)
        existing = await self.openings_repo.get_by_date(target_date)
        if existing is not None:
            logger.info("План для %s уже существует — пропуск", target_date)
            return
        opens_at = self._random_open_moment(today)
        try:
            await self.openings_repo.create(
                BookingDayOpening(
                    business_date=target_date,
                    opens_at=opens_at,
                    is_open=opens_at <= now_utc(),
                    opened_at=now_utc() if opens_at <= now_utc() else None,
                    mode=OpeningMode.AUTO,
                )
            )
            await self.session.commit()
            logger.info("Создан план открытия %s на %s", target_date, opens_at.isoformat())
        except IntegrityError:
            await self.session.rollback()

    async def open_due(self) -> list[BookingDayOpening]:
        """Открывает дни, у которых наступило плановое время."""
        opened = await self.openings_repo.open_due(now_utc())
        if opened:
            await self.session.commit()
            for item in opened:
                logger.info("День %s открыт для бронирования", item.business_date)
        else:
            await self.session.rollback()
        return opened

    async def list_range(self, date_from: date, date_to: date) -> list[BookingDayOpening]:
        """Список планов открытия за период."""
        if date_to < date_from:
            raise ValidationError("Некорректный диапазон дат")
        return await self.openings_repo.list_range(date_from, date_to)

    async def set_manual(
        self,
        business_date: date,
        *,
        is_open: bool,
        admin_id=None,
    ) -> BookingDayOpening:
        """Ручное открытие/закрытие дня администратором."""
        now = now_utc()
        if business_date < club_today():
            raise ValidationError("Нельзя менять прошедший день")
        opening = await self.openings_repo.get_by_date(business_date, for_update=True)
        if opening is None:
            if not is_open:
                raise NotFoundError("План открытия для дня не найден")
            opening = await self.openings_repo.create(
                BookingDayOpening(
                    business_date=business_date,
                    opens_at=now,
                    is_open=True,
                    opened_at=now,
                    mode=OpeningMode.MANUAL,
                )
            )
        else:
            await self.openings_repo.set_open(
                opening,
                is_open=is_open,
                now=now,
                closed_by_id=admin_id,
                mode=OpeningMode.MANUAL,
            )
        await self.session.commit()
        logger.info(
            "Ручное %s дня %s (admin_id=%s)",
            "открытие" if is_open else "закрытие",
            business_date,
            admin_id,
        )
        return opening

    @staticmethod
    def now() -> datetime:
        """Текущее локальное время клуба (для ответов/логов)."""
        return club_now()
