"""Репозиторий броней — все операции с таблицей ``bookings``.

Здесь нет бизнес-правил, но есть важные технические гарантии:
* вставка группы холдов одной транзакцией (при конфликте откатывается вся
  группа — частично забронировать «половину» нельзя);
* снятие просроченных холдов до вставки новых, чтобы уникальный индекс не
  держал слот дольше TTL даже при задержке воркера;
* выборки для пользователя и админки с пагинацией.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any

from sqlalchemy import func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models import Booking, BookingStatus
from app.repositories.base import BaseRepository

# Статусы, которые занимают слот (для проверок доступности).
ACTIVE_STATUSES = (BookingStatus.HELD, BookingStatus.CONFIRMED, BookingStatus.BLOCKED)


class BookingsRepository(BaseRepository):
    """Операции чтения/записи броней."""

    def __init__(self, session: AsyncSession) -> None:
        """Инициализирует репозиторий броней."""
        super().__init__(session)

    # ------------------------------------------------------------------
    # Чтение
    # ------------------------------------------------------------------
    async def get(self, booking_id: uuid.UUID, *, for_update: bool = False) -> Booking | None:
        """Возвращает бронь по id (опционально с блокировкой строки)."""
        stmt = select(Booking).options(selectinload(Booking.court)).where(Booking.id == booking_id)
        if for_update:
            stmt = stmt.with_for_update()
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def list_by_ids(self, ids: list[uuid.UUID], *, for_update: bool = False) -> list[Booking]:
        """Возвращает брони по списку id."""
        if not ids:
            return []
        stmt = (
            select(Booking)
            .options(selectinload(Booking.court))
            .where(Booking.id.in_(ids))
            .order_by(Booking.slot_start)
        )
        if for_update:
            stmt = stmt.with_for_update()
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def list_group(self, group_id: uuid.UUID, *, for_update: bool = False) -> list[Booking]:
        """Возвращает все строки одной операции бронирования."""
        stmt = (
            select(Booking)
            .options(selectinload(Booking.court))
            .where(Booking.group_id == group_id)
            .order_by(Booking.slot_start)
        )
        if for_update:
            stmt = stmt.with_for_update()
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def list_active_by_court_date(self, court_id: uuid.UUID, business_date) -> list[Booking]:
        """Активные брони корта на рабочий день (для карты доступности)."""
        stmt = (
            select(Booking)
            .where(
                Booking.court_id == court_id,
                Booking.business_date == business_date,
                Booking.status.in_(ACTIVE_STATUSES),
                # Просроченный, но ещё не снятый воркером hold считаем свободным.
                (Booking.status != BookingStatus.HELD) | (Booking.hold_expires_at > func.now()),
            )
            .order_by(Booking.slot_start)
        )
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def list_active_by_courts_date(self, court_ids: list[uuid.UUID], business_date) -> list[Booking]:
        """Активные брони нескольких кортов на день (оптимизация карты)."""
        if not court_ids:
            return []
        stmt = (
            select(Booking)
            .where(
                Booking.court_id.in_(court_ids),
                Booking.business_date == business_date,
                Booking.status.in_(ACTIVE_STATUSES),
                (Booking.status != BookingStatus.HELD) | (Booking.hold_expires_at > func.now()),
            )
            .order_by(Booking.court_id, Booking.slot_start)
        )
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def find_active_conflicts(
        self,
        court_id: uuid.UUID,
        slot_starts: list[datetime],
    ) -> list[Booking]:
        """Ищет активные брони на указанные слоты (быстрая проверка перед вставкой)."""
        if not slot_starts:
            return []
        stmt = select(Booking).where(
            Booking.court_id == court_id,
            Booking.slot_start.in_(slot_starts),
            Booking.status.in_(ACTIVE_STATUSES),
            (Booking.status != BookingStatus.HELD) | (Booking.hold_expires_at > func.now()),
        )
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    # ------------------------------------------------------------------
    # Запись
    # ------------------------------------------------------------------
    async def create_many(self, rows: list[Booking]) -> list[Booking]:
        """Вставляет группу броней одной транзакцией.

        При нарушении уникального индекса SQLAlchemy выбросит IntegrityError;
        сервисный слой откатит транзакцию целиком и вернёт 409.
        """
        if not rows:
            return []
        self.session.add_all(rows)
        await self.session.flush()
        return rows

    async def expire_stale_for_slots(
        self, court_id: uuid.UUID, slot_starts: list[datetime], now: datetime
    ) -> int:
        """Помечает просроченные холды на указанных слотах как expired."""
        if not slot_starts:
            return 0
        stmt = (
            update(Booking)
            .where(
                Booking.court_id == court_id,
                Booking.slot_start.in_(slot_starts),
                Booking.status == BookingStatus.HELD,
                Booking.hold_expires_at < now,
            )
            .values(status=BookingStatus.EXPIRED, updated_at=now, hold_expires_at=None)
            .returning(Booking.id)
        )
        result = await self.session.execute(stmt)
        return len(result.scalars().all())

    async def confirm_group(self, group_id: uuid.UUID, now: datetime) -> list[Booking]:
        """Переводит все неистёкшие холды группы в confirmed.

        Условие ``hold_expires_at > now`` закрывает гонку с воркером,
        который мог снять холд в этот же момент.
        """
        stmt = (
            update(Booking)
            .where(
                Booking.group_id == group_id,
                Booking.status == BookingStatus.HELD,
                Booking.hold_expires_at > now,
            )
            .values(status=BookingStatus.CONFIRMED, hold_expires_at=None, updated_at=now)
            .returning(Booking)
        )
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def cancel(
        self,
        ids: list[uuid.UUID],
        *,
        actor_id: uuid.UUID | None,
        actor_role: str,
        reason: str | None,
        now: datetime,
        allowed_statuses: tuple[BookingStatus, ...] = (BookingStatus.HELD, BookingStatus.CONFIRMED),
        owner_id: uuid.UUID | None = None,
    ) -> list[Booking]:
        """Отменяет выбранные строки броней.

        ``owner_id`` ограничивает отмену владельцем (пользователь не может
        отменить чужую бронь). Админ передаёт ``owner_id=None``.
        """
        if not ids:
            return []
        stmt = (
            update(Booking)
            .where(Booking.id.in_(ids), Booking.status.in_(allowed_statuses))
            .values(
                status=BookingStatus.CANCELLED,
                cancelled_by_id=actor_id,
                cancelled_by_role=actor_role,
                cancelled_at=now,
                cancel_reason=reason,
                hold_expires_at=None,
                updated_at=now,
            )
            .returning(Booking)
        )
        if owner_id is not None:
            stmt = stmt.where(Booking.user_id == owner_id)
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def expire_holds(self, now: datetime) -> list[Booking]:
        """Снимает все просроченные холды (вызывается Celery каждые 60 секунд)."""
        stmt = (
            update(Booking)
            .where(
                Booking.status == BookingStatus.HELD,
                Booking.hold_expires_at < now,
            )
            .values(status=BookingStatus.EXPIRED, hold_expires_at=None, updated_at=now)
            .returning(Booking)
        )
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    # ------------------------------------------------------------------
    # Выборки для кабинета и админки
    # ------------------------------------------------------------------
    async def user_bookings(
        self,
        user_id: uuid.UUID,
        *,
        now: datetime,
        include_past: bool = False,
        limit: int = 100,
        offset: int = 0,
    ) -> tuple[list[Booking], int]:
        """Предстоящие (по умолчанию) брони пользователя + общее количество.

        ИЗМЕНЕНО: no_show/no_pay всегда показываются в кабинете, даже если
        слот уже прошёл — пользователь должен видеть, по какой брони у него
        открыт вопрос с клубом.
        """
        conditions = [Booking.user_id == user_id]
        if not include_past:
            conditions.append(
                or_(
                    Booking.slot_end >= now,
                    Booking.status.in_((BookingStatus.NO_SHOW, BookingStatus.NO_PAY)),
                )
            )
        count_stmt = select(func.count()).select_from(Booking).where(*conditions)
        total = int((await self.session.execute(count_stmt)).scalar_one())
        stmt = (
            select(Booking)
            .options(selectinload(Booking.court))
            .where(*conditions)
            .order_by(Booking.slot_start)
            .limit(limit)
            .offset(offset)
        )
        result = await self.session.execute(stmt)
        return list(result.scalars().all()), total

    async def count_unresolved_penalty_groups(self, user_id: uuid.UUID) -> int:
        """Считает нерешённые случаи no_show/no_pay по разным группам.

        Один случай — одна группа слотов, а не каждая строка: если админ
        отметил неявку на два слота одной брони, это одно нарушение.
        """
        stmt = (
            select(func.count(func.distinct(Booking.group_id)))
            .select_from(Booking)
            .where(
                Booking.user_id == user_id,
                Booking.penalty_points > 0,
                Booking.penalty_resolved.is_(False),
            )
        )
        return int((await self.session.execute(stmt)).scalar_one())

    async def list_past_confirmed(
        self,
        *,
        now: datetime,
        date_to: date | None = None,
    ) -> list[Booking]:
        """Прошедшие подтверждённые брони для массового разбора админом."""
        conditions: list[Any] = [
            Booking.status == BookingStatus.CONFIRMED,
            Booking.slot_end < now,
        ]
        if date_to is not None:
            conditions.append(Booking.business_date <= date_to)
        stmt = (
            select(Booking)
            .options(selectinload(Booking.court))
            .where(*conditions)
            .order_by(Booking.business_date, Booking.slot_start)
        )
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def set_status_many(
        self,
        ids: list[uuid.UUID],
        *,
        values: dict[str, Any],
        now: datetime,
    ) -> list[Booking]:
        """Массово обновляет статус и связанные поля выбранных броней."""
        if not ids:
            return []
        stmt = (
            update(Booking)
            .where(Booking.id.in_(ids))
            .values(**{**values, "updated_at": now})
            .returning(Booking)
        )
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def resolve_penalty_group(
        self,
        *,
        user_id: uuid.UUID,
        group_id: uuid.UUID,
        actor_id: uuid.UUID | None,
        now: datetime,
    ) -> list[Booking]:
        """Снимает штраф по всей группе броней (один инцидент)."""
        stmt = (
            update(Booking)
            .where(
                Booking.user_id == user_id,
                Booking.group_id == group_id,
                Booking.penalty_points > 0,
                Booking.penalty_resolved.is_(False),
            )
            .values(
                penalty_resolved=True,
                penalty_resolved_at=now,
                penalty_resolved_by_id=actor_id,
                updated_at=now,
            )
            .returning(Booking)
        )
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def resolve_user_penalties(
        self,
        *,
        user_id: uuid.UUID,
        actor_id: uuid.UUID | None,
        now: datetime,
    ) -> list[Booking]:
        """Снимает все нерешённые штрафы пользователя (решение админа)."""
        stmt = (
            update(Booking)
            .where(
                Booking.user_id == user_id,
                Booking.penalty_points > 0,
                Booking.penalty_resolved.is_(False),
            )
            .values(
                penalty_resolved=True,
                penalty_resolved_at=now,
                penalty_resolved_by_id=actor_id,
                updated_at=now,
            )
            .returning(Booking)
        )
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def admin_list(
        self,
        *,
        date_from=None,
        date_to=None,
        court_id: uuid.UUID | None = None,
        statuses: list[BookingStatus] | None = None,
        user_id: uuid.UUID | None = None,
        group_id: uuid.UUID | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> tuple[list[Booking], int]:
        """Список броней с фильтрами и пагинацией для админ-панели."""
        conditions: list[Any] = []
        if date_from is not None:
            conditions.append(Booking.business_date >= date_from)
        if date_to is not None:
            conditions.append(Booking.business_date <= date_to)
        if court_id is not None:
            conditions.append(Booking.court_id == court_id)
        if statuses:
            conditions.append(Booking.status.in_(statuses))
        if user_id is not None:
            conditions.append(Booking.user_id == user_id)
        if group_id is not None:
            conditions.append(Booking.group_id == group_id)

        count_stmt = select(func.count()).select_from(Booking).where(*conditions)
        total = int((await self.session.execute(count_stmt)).scalar_one())
        stmt = (
            select(Booking)
            .options(selectinload(Booking.court))
            .where(*conditions)
            .order_by(Booking.business_date.desc(), Booking.slot_start.desc())
            .limit(limit)
            .offset(offset)
        )
        result = await self.session.execute(stmt)
        return list(result.scalars().all()), total

    async def group_total(
        self, group_id: uuid.UUID, statuses: tuple[BookingStatus, ...] = (BookingStatus.HELD,)
    ) -> tuple[int, Any]:
        """Возвращает (количество строк, сумма final_price) по группе."""
        stmt = (
            select(func.count(), func.coalesce(func.sum(Booking.final_price), 0))
            .select_from(Booking)
            .where(Booking.group_id == group_id, Booking.status.in_(statuses))
        )
        result = await self.session.execute(stmt)
        count, total = result.one()
        return int(count), total

    async def set_payment(
        self,
        group_id: uuid.UUID,
        *,
        is_paid: bool,
        payment_status,
        payment_id: str | None,
        now: datetime,
        statuses: tuple[BookingStatus, ...] = (BookingStatus.HELD, BookingStatus.CONFIRMED),
    ) -> list[Booking]:
        """Обновляет статус оплаты всех строк группы."""
        stmt = (
            update(Booking)
            .where(Booking.group_id == group_id, Booking.status.in_(statuses))
            .values(
                is_paid=is_paid,
                payment_status=payment_status,
                payment_id=payment_id,
                updated_at=now,
            )
            .returning(Booking)
        )
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def update_fields(
        self,
        booking_id: uuid.UUID,
        *,
        values: dict[str, Any],
        now: datetime,
    ) -> Booking | None:
        """Точечно обновляет поля брони (используется админкой)."""
        values = {**values, "updated_at": now}
        stmt = (
            update(Booking)
            .where(Booking.id == booking_id)
            .values(**values)
            .returning(Booking)
        )
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()
