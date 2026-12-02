"""Бронирование: создание холдов, подтверждение, отмена, кабинет.

Главное требование ТЗ — полное отсутствие гонок. Гарантия двухуровневая:
1) быстрая проверка конфликтов перед вставкой (понятная ошибка клиенту);
2) частичный уникальный индекс БД ``uq_bookings_active_slot`` — последняя
   линия защиты: даже при одновременных запросах вторая транзакция получит
   IntegrityError и откатится целиком.
"""

from __future__ import annotations

import logging
import uuid
from collections import defaultdict
from datetime import date, datetime, timedelta
from decimal import Decimal

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.models import (
    Booking,
    BookingSource,
    BookingStatus,
    NotificationOutbox,
    PromoCode,
)
from app.repositories.bookings import BookingsRepository
from app.repositories.courts import CourtsRepository
from app.repositories.day_openings import DayOpeningsRepository
from app.repositories.outbox import NotificationOutboxRepository
from app.repositories.promo_codes import PromoCodesRepository
from app.security.tokens import UserPrincipal
from app.services.dto import GroupSummary, HoldResult, PriceInfo
from app.services.exceptions import ConflictError, ForbiddenError, NotFoundError, ValidationError
from app.services.pricing import PricingService
from app.services.promo import PromoService
from app.utils.datetime_utils import club_today, generate_slots, now_utc

logger = logging.getLogger(__name__)

# Максимум слотов в одной операции: защита от «простыней» на весь день.
MAX_SLOTS_PER_BOOKING = 8
ZERO = Decimal("0.00")


class BookingService:
    """Бизнес-логика бронирования и отмены."""

    def __init__(
        self,
        session: AsyncSession,
        courts_repo: CourtsRepository,
        bookings_repo: BookingsRepository,
        openings_repo: DayOpeningsRepository,
        promo_repo: PromoCodesRepository,
        outbox_repo: NotificationOutboxRepository,
        pricing_service: PricingService,
        promo_service: PromoService,
    ) -> None:
        """Собирает сервис из репозиториев и вспомогательных сервисов."""
        self.session = session
        self.courts_repo = courts_repo
        self.bookings_repo = bookings_repo
        self.openings_repo = openings_repo
        self.promo_repo = promo_repo
        self.outbox_repo = outbox_repo
        self.pricing_service = pricing_service
        self.promo_service = promo_service

    # ------------------------------------------------------------------
    # Валидация
    # ------------------------------------------------------------------
    def normalize_slots(self, business_date: date, slot_starts: list[datetime]) -> list[datetime]:
        """Проверяет, что слоты принадлежат рабочему дню, и убирает дубли.

        Это защита от подмены даты/времени на клиенте: принимаются только
        моменты, совпадающие с сеткой слотов выбранного дня.
        """
        if not slot_starts:
            raise ValidationError("Не выбрано ни одного слота")
        allowed = {start for start, _ in generate_slots(business_date)}
        normalized: list[datetime] = []
        seen: set[datetime] = set()
        for raw in slot_starts:
            if raw.tzinfo is None:
                raise ValidationError(
                    "Время слота должно содержать часовой пояс (ISO 8601)",
                    details={"slot": raw.isoformat()},
                )
            moment = raw.astimezone(now_utc().tzinfo)
            if moment not in allowed:
                raise ValidationError(
                    "Слот не принадлежит выбранному рабочему дню",
                    details={"slot": raw.isoformat()},
                )
            if moment not in seen:
                seen.add(moment)
                normalized.append(moment)
        if len(normalized) > MAX_SLOTS_PER_BOOKING:
            raise ValidationError(f"За одну операцию можно выбрать не более {MAX_SLOTS_PER_BOOKING} слотов")
        return sorted(normalized)

    async def _ensure_day_bookable(self, business_date: date, now: datetime) -> None:
        """Проверяет, что день открыт для бронирования и не в прошлом."""
        today = club_today()
        if business_date < today:
            raise ValidationError("Нельзя бронировать прошедшую дату")
        if business_date > today + timedelta(days=settings.booking_horizon_days):
            raise ValidationError("Этот день ещё не открыт для бронирования")
        opening = await self.openings_repo.get_by_date(business_date)
        if opening is None or not opening.is_open:
            raise ConflictError(
                "День ещё не открыт для бронирования",
                details={"opens_at": opening.opens_at.isoformat() if opening else None},
            )
        if opening.opens_at > now:
            raise ConflictError(
                "День ещё не открыт для бронирования",
                details={"opens_at": opening.opens_at.isoformat()},
            )

    # ------------------------------------------------------------------
    # Холды
    # ------------------------------------------------------------------
    async def hold_slots(
        self,
        principal: UserPrincipal,
        *,
        court_id: uuid.UUID,
        business_date: date,
        slot_starts: list[datetime],
        promo_code: str | None = None,
    ) -> HoldResult:
        """Создаёт временный холд (15 минут) на выбранные слоты.

        Слоты закрываются атомарно: либо вся группа, либо ни одного слота.
        """
        now = now_utc()
        court = await self.courts_repo.get(court_id)
        if court is None or not court.is_active:
            raise NotFoundError("Корт не найден")

        # ИЗМЕНЕНО: при трёх и более нерешённых no_show/no_pay новых броней
        # нет, пока администратор не снимет штраф. Пользователю не показываем
        # скрытый счётчик — только просьбу связаться с клубом.
        unresolved = await self.bookings_repo.count_unresolved_penalty_groups(principal.user_id)
        if unresolved >= settings.booking_block_penalty_threshold:
            logger.warning(
                "Бронирование заблокировано из-за нерешённых случаев: user_id=%s, cases=%s",
                principal.user_id,
                unresolved,
            )
            raise ForbiddenError(
                "Бронирование временно недоступно. Пожалуйста, свяжитесь с администратором клуба."
            )

        slots = self.normalize_slots(business_date, slot_starts)
        if slots[0] <= now:
            raise ValidationError("Нельзя бронировать уже начавшийся слот")
        await self._ensure_day_bookable(business_date, now)

        resolver = await self.pricing_service.build_resolver(court_id)
        price_infos: list[PriceInfo] = [resolver.resolve(start, business_date) for start in slots]
        base_prices = [info.price for info in price_infos]
        promo_app = await self.promo_service.prepare(promo_code, base_prices, business_date)

        # Снимаем просроченные холды на этих слотах, чтобы они не блокировали
        # вставку до следующего прохода воркера.
        await self.bookings_repo.expire_stale_for_slots(court_id, slots, now)

        conflicts = await self.bookings_repo.find_active_conflicts(court_id, slots)
        if conflicts:
            raise ConflictError(
                "Некоторые слоты уже заняты",
                details={"slots": [c.slot_start.isoformat() for c in conflicts]},
            )

        # Холд не должен жить дольше начала самого раннего слота: иначе можно
        # подтвердить бронь на уже начавшийся слот.
        expires_at = min(
            now + timedelta(minutes=settings.hold_ttl_minutes),
            slots[0],
        )
        group_id = uuid.uuid4()
        total_base = sum(base_prices, ZERO)
        promo = promo_app.promo
        assert promo is None or isinstance(promo, PromoCode)
        slot_ends = {start: end for start, end in generate_slots(business_date)}
        rows: list[Booking] = []
        for slot_index, start in enumerate(slots):
            end = slot_ends[start]
            base = base_prices[slot_index]
            discount = promo_app.discounts[slot_index]
            rows.append(
                Booking(
                    group_id=group_id,
                    court_id=court_id,
                    user_id=principal.user_id,
                    user_name=principal.name,
                    user_email=principal.email,
                    # ИЗМЕНЕНО: раньше после user_email шёл created_by_id без Telegram snapshot.
                    # Сохраняем chat_id из подтверждённого JWT,
                    # чтобы outbox мог адресовать Telegram после создания брони.
                    user_telegram_chat_id=principal.telegram_chat_id,
                    created_by_id=principal.user_id,
                    created_by_role=principal.role.value,
                    business_date=business_date,
                    slot_start=start,
                    slot_end=end,
                    status=BookingStatus.HELD,
                    base_price=base,
                    discount_amount=discount,
                    final_price=base - discount,
                    currency=price_infos[slot_index].currency,
                    promo_code_id=promo.id if promo else None,
                    discount_meta=(
                        {
                            "promo_code": promo.code,
                            # discount_type может быть как enum, так и строкой
                            # (свежесозданный объект до перечитывания из БД).
                            "discount_type": getattr(promo.discount_type, "value", promo.discount_type),
                            "discount_value": str(promo.discount_value),
                        }
                        if promo
                        else None
                    ),
                    hold_expires_at=expires_at,
                    source=BookingSource.USER,
                )
            )

        try:
            await self.bookings_repo.create_many(rows)
            await self.session.commit()
        except IntegrityError as exc:
            # Гонка: слот заняли между проверкой и вставкой. Откатываем всю
            # группу, чтобы не осталось частично забронированных слотов.
            await self.session.rollback()
            logger.warning("Конфликт при создании холдов: %s", exc)
            raise ConflictError("Некоторые слоты только что заняли. Выберите другое время") from exc

        logger.info(
            "Создан холд: group_id=%s user_id=%s court_id=%s slots=%s сумма=%s",
            group_id,
            principal.user_id,
            court_id,
            len(rows),
            total_base - promo_app.total_discount,
        )
        return HoldResult(
            group_id=group_id,
            bookings=rows,
            expires_at=expires_at,
            total_price=total_base - promo_app.total_discount,
            total_discount=promo_app.total_discount,
            currency=price_infos[0].currency,
        )

    # ------------------------------------------------------------------
    # Подтверждение
    # ------------------------------------------------------------------
    async def confirm_group(self, principal: UserPrincipal, group_id: uuid.UUID) -> GroupSummary:
        """Подтверждает все холды группы (идемпотентно для уже подтверждённых)."""
        now = now_utc()
        rows = await self.bookings_repo.list_group(group_id, for_update=True)
        if not rows:
            raise NotFoundError("Бронирование не найдено")
        if not principal.is_admin and any(row.user_id != principal.user_id for row in rows):
            raise ForbiddenError("Нельзя подтвердить чужое бронирование")

        statuses = {row.status for row in rows}
        if statuses == {BookingStatus.CONFIRMED}:
            # Повторный вызов confirm — безопасен, возвращаем актуальные данные.
            return self._summary(group_id, rows)

        if BookingStatus.EXPIRED in statuses or BookingStatus.CANCELLED in statuses:
            raise ConflictError("Холд истёк или бронь отменена — выберите слоты заново")
        if statuses != {BookingStatus.HELD}:
            raise ConflictError("Подтвердить можно только активный холд")
        if any(row.hold_expires_at is None or row.hold_expires_at <= now for row in rows):
            raise ConflictError("Время удержания истекло — выберите слоты заново")

        # Атомарно расходуем лимит промокода (если он применялся).
        promo_ids = {row.promo_code_id for row in rows if row.promo_code_id}
        for promo_id in promo_ids:
            if not await self.promo_repo.consume_one(promo_id):
                raise ConflictError("Промокод больше не действует — оформите бронь без него")

        confirmed = await self.bookings_repo.confirm_group(group_id, now)
        if len(confirmed) != len(rows):
            # Кто-то (воркер) успел изменить статус параллельно.
            raise ConflictError("Не удалось подтвердить бронь: часть слотов уже освобождена")

        self._add_outbox_event("booking_confirmed", confirmed, court_name=rows[0].court.name if rows[0].court else None)
        await self.session.commit()
        logger.info("Бронь подтверждена: group_id=%s user_id=%s", group_id, principal.user_id)
        return self._summary(group_id, confirmed)

    # ------------------------------------------------------------------
    # Кабинет
    # ------------------------------------------------------------------
    async def get_my_bookings(
        self,
        principal: UserPrincipal,
        *,
        include_past: bool = False,
        limit: int = 100,
        offset: int = 0,
    ) -> tuple[list[Booking], int]:
        """Предстоящие брони пользователя (прошедшие — только по флагу)."""
        return await self.bookings_repo.user_bookings(
            principal.user_id,
            now=now_utc(),
            include_past=include_past,
            limit=limit,
            offset=offset,
        )

    async def get_booking(self, principal: UserPrincipal, booking_id: uuid.UUID) -> Booking:
        """Возвращает бронь владельцу или администратору."""
        booking = await self.bookings_repo.get(booking_id)
        if booking is None:
            raise NotFoundError("Бронирование не найдено")
        if not principal.is_admin and booking.user_id != principal.user_id:
            raise ForbiddenError("Бронирование принадлежит другому пользователю")
        return booking

    async def get_group(self, principal: UserPrincipal, group_id: uuid.UUID) -> GroupSummary:
        """Сводка по группе для страницы брони/оплаты."""
        rows = await self.bookings_repo.list_group(group_id)
        if not rows:
            raise NotFoundError("Бронирование не найдено")
        if not principal.is_admin and any(row.user_id != principal.user_id for row in rows):
            raise ForbiddenError("Бронирование принадлежит другому пользователю")
        return self._summary(group_id, rows)

    # ------------------------------------------------------------------
    # Отмена
    # ------------------------------------------------------------------
    async def cancel_bookings(
        self,
        principal: UserPrincipal,
        booking_ids: list[uuid.UUID],
        *,
        reason: str | None = None,
    ) -> list[Booking]:
        """Отменяет выбранные слоты (частичная отмена поддерживается)."""
        if not booking_ids:
            raise ValidationError("Не переданы брони для отмены")
        rows = await self.bookings_repo.list_by_ids(booking_ids, for_update=True)
        if len(rows) != len(set(booking_ids)):
            raise NotFoundError("Часть броней не найдена")
        if not principal.is_admin and any(row.user_id != principal.user_id for row in rows):
            raise ForbiddenError("Нельзя отменить чужую бронь")
        not_cancellable = [
            row.id for row in rows if row.status not in (BookingStatus.HELD, BookingStatus.CONFIRMED)
        ]
        if not_cancellable:
            raise ConflictError(
                "Часть броней уже отменена или неактивна",
                details={"booking_ids": [str(x) for x in not_cancellable]},
            )

        cancelled = await self.bookings_repo.cancel(
            [row.id for row in rows],
            actor_id=principal.user_id,
            actor_role=principal.role.value,
            reason=reason,
            now=now_utc(),
            owner_id=None if principal.is_admin else principal.user_id,
        )
        if not cancelled:
            raise ConflictError("Не удалось отменить бронирование")
        self._add_outbox_event(
            "booking_cancelled", cancelled, court_name=rows[0].court.name if rows[0].court else None
        )
        await self.session.commit()
        logger.info(
            "Брони отменены: user_id=%s booking_ids=%s", principal.user_id, [str(x.id) for x in cancelled]
        )
        return cancelled

    async def cancel_group(
        self,
        principal: UserPrincipal,
        group_id: uuid.UUID,
        *,
        reason: str | None = None,
    ) -> list[Booking]:
        """Отменяет все слоты группы (например, отказ от всей брони)."""
        rows = await self.bookings_repo.list_group(group_id)
        if not rows:
            raise NotFoundError("Бронирование не найдено")
        if not principal.is_admin and any(row.user_id != principal.user_id for row in rows):
            raise ForbiddenError("Бронирование принадлежит другому пользователю")
        active_ids = [
            row.id for row in rows if row.status in (BookingStatus.HELD, BookingStatus.CONFIRMED)
        ]
        if not active_ids:
            raise ConflictError("В бронировании нет активных слотов")
        return await self.cancel_bookings(principal, active_ids, reason=reason)

    async def release_hold(self, principal: UserPrincipal, group_id: uuid.UUID) -> list[Booking]:
        """Досрочно освобождает слоты незавершённого холда."""
        rows = await self.bookings_repo.list_group(group_id)
        if not rows:
            raise NotFoundError("Бронирование не найдено")
        if not principal.is_admin and any(row.user_id != principal.user_id for row in rows):
            raise ForbiddenError("Бронирование принадлежит другому пользователю")
        held_ids = [row.id for row in rows if row.status == BookingStatus.HELD]
        if not held_ids:
            return []
        return await self.cancel_bookings(principal, held_ids, reason="hold released")

    # ------------------------------------------------------------------
    # Служебные методы
    # ------------------------------------------------------------------
    def _summary(self, group_id: uuid.UUID, rows: list[Booking]) -> GroupSummary:
        """Строит сводку по группе строк броней."""
        total = sum(
            (row.final_price for row in rows if row.status in (BookingStatus.HELD, BookingStatus.CONFIRMED)),
            ZERO,
        )
        statuses = {row.status for row in rows}
        if statuses == {BookingStatus.CANCELLED}:
            status = "cancelled"
        elif BookingStatus.HELD in statuses:
            status = "held"
        elif statuses == {BookingStatus.EXPIRED}:
            status = "expired"
        elif statuses == {BookingStatus.COMPLETED}:
            status = "completed"
        elif statuses == {BookingStatus.NO_SHOW}:
            status = "no_show"
        elif statuses == {BookingStatus.NO_PAY}:
            status = "no_pay"
        elif BookingStatus.CONFIRMED in statuses:
            status = "confirmed"
        else:
            status = "mixed"
        expires = [row.hold_expires_at for row in rows if row.hold_expires_at]
        return GroupSummary(
            group_id=group_id,
            bookings=rows,
            total_price=total,
            currency=rows[0].currency if rows else settings.club_currency,
            status=status,
            expires_at=min(expires) if expires else None,
        )

    def _add_outbox_event(
        self, event_type: str, rows: list[Booking], *, court_name: str | None = None
    ) -> NotificationOutbox | None:
        """Кладёт событие в outbox (в текущей транзакции).

        Событие группируется по ``group_id``: одно уведомление на операцию.
        """
        if not rows:
            return None
        grouped: dict[uuid.UUID, list[Booking]] = defaultdict(list)
        for row in rows:
            grouped[row.group_id].append(row)
        # Возвращаем последнее добавленное событие (нужно редко, для тестов).
        event = None
        for group_id, group_rows in grouped.items():
            first = group_rows[0]
            payload = {
                "group_id": str(group_id),
                "court_id": str(first.court_id),
                "court_name": court_name,
                "business_date": first.business_date.isoformat(),
                "user": {
                    "id": str(first.user_id) if first.user_id else None,
                    "name": first.user_name,
                    "email": first.user_email,
                    # ИЗМЕНЕНО: предыдущий payload содержал только id/name/email.
                    "telegram_chat_id": first.user_telegram_chat_id,
                },
                "slots": [
                    {
                        "booking_id": str(row.id),
                        "slot_start": row.slot_start.isoformat(),
                        "slot_end": row.slot_end.isoformat(),
                        "price": str(row.final_price),
                    }
                    for row in sorted(group_rows, key=lambda r: r.slot_start)
                ],
                "total_price": str(sum((r.final_price for r in group_rows), ZERO)),
                "currency": first.currency,
            }
            event = NotificationOutbox(
                event_type=event_type,
                aggregate_id=str(group_id),
                payload=payload,
            )
            self.session.add(event)
        return event
