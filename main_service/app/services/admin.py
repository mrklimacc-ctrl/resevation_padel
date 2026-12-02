"""Административные операции: корты, тарифы, промокоды, брони, блоки, дни.

Все изменяющие действия администратора пишутся в ``audit_log`` в той же
транзакции, что и само изменение. Ручное бронирование сохраняет снапшот
цены и имени пользователя так же, как обычное.
"""

from __future__ import annotations

import logging
import uuid
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.models import (
    AuditLog,
    Booking,
    BookingSource,
    BookingStatus,
    Court,
    DiscountType,
    NotificationOutbox,
    OpeningMode,
    PaymentStatus,
    PriceRule,
    PromoCode,
)
from app.repositories.audit import AuditRepository
from app.repositories.bookings import BookingsRepository
from app.repositories.courts import CourtsRepository
from app.repositories.day_openings import DayOpeningsRepository
from app.repositories.price_rules import PriceRulesRepository
from app.repositories.promo_codes import PromoCodesRepository
from app.security.tokens import UserPrincipal
from app.services.day_openings import DayOpeningService
from app.services.dto import PromoApplication
from app.services.exceptions import ConflictError, NotFoundError, ValidationError
from app.services.pricing import PricingService
from app.services.promo import PromoService
from app.utils.datetime_utils import club_today, now_utc

logger = logging.getLogger(__name__)

ZERO = Decimal("0.00")
# Статусы, которые админ ставит прошедшей брони вручную.
ATTENDANCE_STATUSES = (BookingStatus.COMPLETED, BookingStatus.NO_SHOW, BookingStatus.NO_PAY)
PENALTY_STATUSES = (BookingStatus.NO_SHOW, BookingStatus.NO_PAY)
_STATUS_LABELS = {
    BookingStatus.COMPLETED: "Завершена",
    BookingStatus.NO_SHOW: "Неявка",
    BookingStatus.NO_PAY: "Не оплачено",
    BookingStatus.CANCELLED: "Отменена",
    BookingStatus.CONFIRMED: "Подтверждена",
}


class AdminService:
    """Бизнес-логика админ-панели."""

    def __init__(
        self,
        session: AsyncSession,
        courts_repo: CourtsRepository,
        price_rules_repo: PriceRulesRepository,
        promo_repo: PromoCodesRepository,
        bookings_repo: BookingsRepository,
        openings_repo: DayOpeningsRepository,
        audit_repo: AuditRepository,
        pricing_service: PricingService,
        promo_service: PromoService,
        day_service: DayOpeningService,
    ) -> None:
        """Принимает сессию, репозитории и вспомогательные сервисы."""
        self.session = session
        self.courts_repo = courts_repo
        self.price_rules_repo = price_rules_repo
        self.promo_repo = promo_repo
        self.bookings_repo = bookings_repo
        self.openings_repo = openings_repo
        self.audit_repo = audit_repo
        self.pricing_service = pricing_service
        self.promo_service = promo_service
        self.day_service = day_service

    # ------------------------------------------------------------------
    # Аудит
    # ------------------------------------------------------------------
    def _audit(
        self,
        principal: UserPrincipal,
        *,
        action: str,
        entity_type: str,
        entity_id: str | uuid.UUID | None,
        payload: dict | None = None,
    ) -> None:
        """Добавляет запись аудита в текущую транзакцию."""
        self.session.add(
            AuditLog(
                actor_id=principal.user_id,
                actor_email=principal.email,
                actor_role=principal.role.value,
                action=action,
                entity_type=entity_type,
                entity_id=str(entity_id) if entity_id is not None else None,
                payload=payload,
            )
        )

    async def list_audit(self, *, limit: int = 100, offset: int = 0) -> list[AuditLog]:
        """Последние записи аудита для админ-панели."""
        return await self.audit_repo.list(limit=limit, offset=offset)

    # ------------------------------------------------------------------
    # Корты
    # ------------------------------------------------------------------
    async def list_courts(self, *, include_inactive: bool = True) -> list[Court]:
        """Список кортов (для админки — включая неактивные)."""
        return await self.courts_repo.list(active_only=not include_inactive)

    async def create_court(
        self,
        principal: UserPrincipal,
        *,
        name: str,
        description: str | None = None,
        sort_order: int = 0,
        is_active: bool = True,
    ) -> Court:
        """Создаёт корт с проверкой уникальности названия."""
        name = name.strip()
        if not name:
            raise ValidationError("Название корта не может быть пустым")
        if await self.courts_repo.get_by_name(name):
            raise ConflictError("Корт с таким названием уже существует")
        court = Court(name=name, description=description, sort_order=sort_order, is_active=is_active)
        self._audit(
            principal,
            action="court.create",
            entity_type="court",
            entity_id=None,
            payload={"name": name},
        )
        try:
            await self.courts_repo.create(court)
            await self.session.commit()
        except IntegrityError as exc:
            await self.session.rollback()
            raise ConflictError("Корт с таким названием уже существует") from exc
        logger.info("Создан корт %s (%s)", court.name, court.id)
        return court

    async def update_court(
        self,
        principal: UserPrincipal,
        court_id: uuid.UUID,
        values: dict[str, Any],
    ) -> Court:
        """Обновляет поля корта (кроме id/служебных)."""
        court = await self.courts_repo.get(court_id, for_update=True)
        if court is None:
            raise NotFoundError("Корт не найден")
        allowed = {"name", "description", "sort_order", "is_active"}
        unknown = set(values) - allowed
        if unknown:
            raise ValidationError("Недопустимые поля", details={"fields": sorted(unknown)})
        if "name" in values:
            new_name = str(values["name"]).strip()
            if not new_name:
                raise ValidationError("Название корта не может быть пустым")
            if new_name != court.name:
                existing = await self.courts_repo.get_by_name(new_name)
                if existing is not None:
                    raise ConflictError("Корт с таким названием уже существует")
            values["name"] = new_name
        old = {key: getattr(court, key) for key in values}
        for key, value in values.items():
            setattr(court, key, value)
        self._audit(
            principal,
            action="court.update",
            entity_type="court",
            entity_id=court.id,
            payload={"before": _jsonable(old), "after": _jsonable(values)},
        )
        await self.session.flush()
        await self.session.commit()
        logger.info("Обновлён корт %s: %s", court.id, list(values))
        return court

    async def delete_court(self, principal: UserPrincipal, court_id: uuid.UUID) -> None:
        """Удаляет корт, если у него нет истории броней."""
        court = await self.courts_repo.get(court_id)
        if court is None:
            raise NotFoundError("Корт не найден")
        if await self.courts_repo.count_bookings(court_id) > 0:
            raise ConflictError("Нельзя удалить корт с историей броней — деактивируйте его")
        self._audit(
            principal,
            action="court.delete",
            entity_type="court",
            entity_id=court.id,
            payload={"name": court.name},
        )
        await self.courts_repo.delete(court)
        await self.session.commit()
        logger.info("Удалён корт %s", court_id)

    # ------------------------------------------------------------------
    # Тарифы
    # ------------------------------------------------------------------
    async def list_price_rules(self, *, court_id: uuid.UUID | None = None) -> list[PriceRule]:
        """Все тарифы (включая неактивные) для админки."""
        return await self.price_rules_repo.list(court_id=court_id, active_only=False)

    @staticmethod
    def _validate_rule_fields(start, end, weekday: int, price: Decimal) -> None:
        """Проверяет корректность тарифного правила."""
        if not 0 <= weekday <= 6:
            raise ValidationError("День недели должен быть от 0 (пн) до 6 (вс)")
        if start >= end:
            raise ValidationError("Время начала должно быть меньше времени окончания")
        if price < ZERO:
            raise ValidationError("Цена не может быть отрицательной")

    async def create_price_rule(
        self,
        principal: UserPrincipal,
        *,
        court_id: uuid.UUID | None,
        weekday: int,
        start_time,
        end_time,
        price: Decimal,
        currency: str,
        is_active: bool = True,
        valid_from: date | None = None,
        valid_to: date | None = None,
    ) -> PriceRule:
        """Создаёт тарифное правило (для корта или общее)."""
        self._validate_rule_fields(start_time, end_time, weekday, price)
        if court_id is not None and await self.courts_repo.get(court_id) is None:
            raise NotFoundError("Корт не найден")
        rule = PriceRule(
            court_id=court_id,
            weekday=weekday,
            start_time=start_time,
            end_time=end_time,
            price=price,
            currency=currency,
            is_active=is_active,
            valid_from=valid_from,
            valid_to=valid_to,
        )
        self._audit(
            principal,
            action="price_rule.create",
            entity_type="price_rule",
            entity_id=None,
            payload={"court_id": str(court_id) if court_id else None, "weekday": weekday,
                     "start": str(start_time), "end": str(end_time), "price": str(price)},
        )
        await self.price_rules_repo.create(rule)
        await self.session.commit()
        logger.info("Создан тариф %s", rule.id)
        return rule

    async def update_price_rule(
        self,
        principal: UserPrincipal,
        rule_id: uuid.UUID,
        values: dict[str, Any],
    ) -> PriceRule:
        """Обновляет тарифное правило с проверкой итоговых значений."""
        rule = await self.price_rules_repo.get(rule_id)
        if rule is None:
            raise NotFoundError("Тариф не найден")
        allowed = {"court_id", "weekday", "start_time", "end_time", "price", "currency",
                   "is_active", "valid_from", "valid_to"}
        unknown = set(values) - allowed
        if unknown:
            raise ValidationError("Недопустимые поля", details={"fields": sorted(unknown)})
        start = values.get("start_time", rule.start_time)
        end = values.get("end_time", rule.end_time)
        weekday = values.get("weekday", rule.weekday)
        price = Decimal(values.get("price", rule.price))
        self._validate_rule_fields(start, end, weekday, price)
        if values.get("court_id") is not None:
            if await self.courts_repo.get(values["court_id"]) is None:
                raise NotFoundError("Корт не найден")
        old = {key: getattr(rule, key) for key in values}
        for key, value in values.items():
            setattr(rule, key, value)
        self._audit(
            principal,
            action="price_rule.update",
            entity_type="price_rule",
            entity_id=rule.id,
            payload={"before": _jsonable(old), "after": _jsonable(values)},
        )
        await self.session.flush()
        await self.session.commit()
        logger.info("Обновлён тариф %s: %s", rule.id, list(values))
        return rule

    async def delete_price_rule(self, principal: UserPrincipal, rule_id: uuid.UUID) -> None:
        """Удаляет тарифное правило."""
        rule = await self.price_rules_repo.get(rule_id)
        if rule is None:
            raise NotFoundError("Тариф не найден")
        self._audit(
            principal,
            action="price_rule.delete",
            entity_type="price_rule",
            entity_id=rule.id,
        )
        await self.price_rules_repo.delete(rule)
        await self.session.commit()
        logger.info("Удалён тариф %s", rule_id)

    # ------------------------------------------------------------------
    # Промокоды
    # ------------------------------------------------------------------
    async def list_promo_codes(self) -> list[PromoCode]:
        """Все промокоды для админки."""
        return await self.promo_repo.list(active_only=False)

    async def create_promo_code(
        self,
        principal: UserPrincipal,
        *,
        code: str,
        discount_type: DiscountType,
        discount_value: Decimal,
        description: str | None = None,
        valid_from: date | None = None,
        valid_to: date | None = None,
        max_uses: int | None = None,
        is_active: bool = True,
    ) -> PromoCode:
        """Создаёт промокод (код приводится к верхнему регистру)."""
        code = code.strip().upper()
        if not code:
            raise ValidationError("Код промокода не может быть пустым")
        if discount_value <= ZERO:
            raise ValidationError("Размер скидки должен быть положительным")
        if discount_type == DiscountType.PERCENT and discount_value > 100:
            raise ValidationError("Процентная скидка не может быть больше 100")
        if await self.promo_repo.get_by_code(code):
            raise ConflictError("Промокод с таким кодом уже существует")
        promo = PromoCode(
            code=code,
            description=description,
            discount_type=discount_type,
            discount_value=discount_value,
            valid_from=valid_from,
            valid_to=valid_to,
            max_uses=max_uses,
            is_active=is_active,
        )
        self._audit(
            principal,
            action="promo_code.create",
            entity_type="promo_code",
            entity_id=None,
            payload={"code": code, "type": discount_type.value, "value": str(discount_value)},
        )
        try:
            await self.promo_repo.create(promo)
            await self.session.commit()
        except IntegrityError as exc:
            await self.session.rollback()
            raise ConflictError("Промокод с таким кодом уже существует") from exc
        logger.info("Создан промокод %s", code)
        return promo

    async def update_promo_code(
        self,
        principal: UserPrincipal,
        promo_id: uuid.UUID,
        values: dict[str, Any],
    ) -> PromoCode:
        """Обновляет промокод с проверкой допустимых полей и значений."""
        promo = await self.promo_repo.get(promo_id)
        if promo is None:
            raise NotFoundError("Промокод не найден")
        allowed = {"code", "description", "discount_type", "discount_value",
                   "valid_from", "valid_to", "max_uses", "is_active"}
        unknown = set(values) - allowed
        if unknown:
            raise ValidationError("Недопустимые поля", details={"fields": sorted(unknown)})
        if "code" in values:
            new_code = str(values["code"]).strip().upper()
            if new_code != promo.code and await self.promo_repo.get_by_code(new_code):
                raise ConflictError("Промокод с таким кодом уже существует")
            values["code"] = new_code
        discount_value = Decimal(values.get("discount_value", promo.discount_value))
        discount_type = values.get("discount_type", promo.discount_type)
        if discount_value <= ZERO:
            raise ValidationError("Размер скидки должен быть положительным")
        if discount_type == DiscountType.PERCENT and discount_value > 100:
            raise ValidationError("Процентная скидка не может быть больше 100")
        old = {key: getattr(promo, key) for key in values}
        for key, value in values.items():
            setattr(promo, key, value)
        self._audit(
            principal,
            action="promo_code.update",
            entity_type="promo_code",
            entity_id=promo.id,
            payload={"before": _jsonable(old), "after": _jsonable(values)},
        )
        await self.session.flush()
        await self.session.commit()
        logger.info("Обновлён промокод %s", promo.code)
        return promo

    async def delete_promo_code(self, principal: UserPrincipal, promo_id: uuid.UUID) -> None:
        """Удаляет промокод (ссылки в бронях станут NULL)."""
        promo = await self.promo_repo.get(promo_id)
        if promo is None:
            raise NotFoundError("Промокод не найден")
        self._audit(
            principal,
            action="promo_code.delete",
            entity_type="promo_code",
            entity_id=promo.id,
            payload={"code": promo.code},
        )
        await self.promo_repo.delete(promo)
        await self.session.commit()
        logger.info("Удалён промокод %s", promo_id)

    # ------------------------------------------------------------------
    # Брони
    # ------------------------------------------------------------------
    async def list_bookings(
        self,
        *,
        date_from: date | None = None,
        date_to: date | None = None,
        court_id: uuid.UUID | None = None,
        statuses: list[BookingStatus] | None = None,
        user_id: uuid.UUID | None = None,
        group_id: uuid.UUID | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> tuple[list[Booking], int]:
        """Список броней с фильтрами для админ-панели."""
        return await self.bookings_repo.admin_list(
            date_from=date_from,
            date_to=date_to,
            court_id=court_id,
            statuses=statuses,
            user_id=user_id,
            group_id=group_id,
            limit=limit,
            offset=offset,
        )

    async def get_booking(self, booking_id: uuid.UUID) -> Booking:
        """Бронь по id для админки."""
        booking = await self.bookings_repo.get(booking_id)
        if booking is None:
            raise NotFoundError("Бронирование не найдено")
        return booking

    async def update_booking(
        self,
        principal: UserPrincipal,
        booking_id: uuid.UUID,
        values: dict[str, Any],
    ) -> Booking:
        """Точечно правит бронь: заметка, оплата, подтверждение, статус, имя.

        ИЗМЕНЕНО: добавлена смена статуса на completed/no_show/no_pay и
        управление скрытым штрафным баллом. Статус неявки/неоплаты можно
        поставить только после начала слота, чтобы не освобождать будущее
        время задним числом.
        """
        if not values:
            raise ValidationError("Нет полей для обновления")
        booking = await self.bookings_repo.get(booking_id)
        if booking is None:
            raise NotFoundError("Бронирование не найдено")
        allowed = {
            "admin_note",
            "is_paid",
            "payment_status",
            "is_confirmed",
            "user_name",
            "user_email",
            "status",
        }
        unknown = set(values) - allowed
        if unknown:
            raise ValidationError("Недопустимые поля", details={"fields": sorted(unknown)})

        now = now_utc()
        update_values = dict(values)
        new_status: BookingStatus | None = update_values.get("status")
        status_changed = False
        if new_status is not None:
            if not isinstance(new_status, BookingStatus):
                try:
                    new_status = BookingStatus(str(new_status))
                except ValueError as exc:
                    raise ValidationError("Недопустимый статус брони") from exc
            if new_status not in (*ATTENDANCE_STATUSES, BookingStatus.CANCELLED):
                raise ValidationError(
                    "Админ может перевести бронь только в completed, no_show, no_pay или cancelled"
                )
            if new_status in ATTENDANCE_STATUSES and booking.slot_start > now:
                raise ValidationError("Статус завершения можно поставить только после начала слота")
            status_changed = new_status != booking.status
            if not status_changed:
                # Повторная установка того же статуса не должна заново
                # открывать уже снятый штраф.
                update_values.pop("status", None)
            else:
                update_values["status"] = new_status
                if new_status in PENALTY_STATUSES:
                    update_values.update(
                        penalty_points=1,
                        penalty_resolved=False,
                        penalty_resolved_at=None,
                        penalty_resolved_by_id=None,
                    )
                else:
                    update_values.update(
                        penalty_points=0,
                        penalty_resolved=False,
                        penalty_resolved_at=None,
                        penalty_resolved_by_id=None,
                    )
                if new_status == BookingStatus.CANCELLED:
                    update_values.update(
                        cancelled_by_id=principal.user_id,
                        cancelled_by_role=principal.role.value,
                        cancelled_at=now,
                        cancel_reason="admin status change",
                        hold_expires_at=None,
                    )
                if new_status == BookingStatus.COMPLETED:
                    update_values["is_confirmed"] = True

        if "is_paid" in update_values:
            update_values["payment_status"] = (
                PaymentStatus.PAID if update_values["is_paid"] else PaymentStatus.UNPAID
            )
        elif "payment_status" in update_values:
            update_values["is_paid"] = update_values["payment_status"] == PaymentStatus.PAID

        old = {
            key: getattr(booking, key)
            for key in set(update_values) | {"is_confirmed", "status"}
            if hasattr(booking, key)
        }
        updated = await self.bookings_repo.update_fields(
            booking_id, values=update_values, now=now
        )
        if updated is None:
            raise NotFoundError("Бронирование не найдено")

        confirmation_changed = old.get("is_confirmed") != updated.is_confirmed
        if status_changed or confirmation_changed:
            if status_changed and new_status is not None:
                status_message = (
                    "Администратор изменил статус вашей брони: "
                    f"{_STATUS_LABELS.get(new_status, new_status.value)}."
                )
            else:
                status_message = (
                    "Администратор подтвердил вашу бронь."
                    if updated.is_confirmed
                    else "Администратор снял подтверждение брони."
                )
            self._add_outbox(
                "booking_status_changed",
                [updated],
                # UPDATE ... RETURNING не загружает relationship; используем
                # корт из исходной selectinload-выборки до изменения строки.
                court_name=booking.court.name if booking.court else None,
                status_message=status_message,
            )
        self._audit(
            principal,
            action="booking.update",
            entity_type="booking",
            entity_id=booking_id,
            payload={"before": _jsonable(old), "after": _jsonable(update_values)},
        )
        await self.session.commit()
        logger.info("Админ обновил бронь %s: %s", booking_id, list(update_values))
        return updated

    async def resolve_penalty(self, principal: UserPrincipal, booking_id: uuid.UUID) -> Booking:
        """Снимает штраф по всей группе, к которой относится бронь."""
        booking = await self.bookings_repo.get(booking_id)
        if booking is None:
            raise NotFoundError("Бронирование не найдено")
        if booking.user_id is None or booking.penalty_points <= 0 or booking.penalty_resolved:
            raise ConflictError("У этой брони нет нерешённого штрафа")
        now = now_utc()
        updated = await self.bookings_repo.resolve_penalty_group(
            user_id=booking.user_id,
            group_id=booking.group_id,
            actor_id=principal.user_id,
            now=now,
        )
        if not updated:
            raise ConflictError("Штраф уже снят или бронь изменилась")
        self._audit(
            principal,
            action="booking.penalty_resolve",
            entity_type="booking",
            entity_id=booking.group_id,
            payload={"user_id": str(booking.user_id), "group_id": str(booking.group_id)},
        )
        await self.session.commit()
        # Core UPDATE не обновляет ORM-объект в identity map — перечитываем
        # строку, чтобы ответ содержал актуальные penalty_* поля.
        await self.session.refresh(booking)
        logger.info("Админ снял штраф по группе %s", booking.group_id)
        return booking

    async def resolve_user_penalties(self, principal: UserPrincipal, user_id: uuid.UUID) -> int:
        """Снимает все нерешённые штрафы пользователя одним действием."""
        now = now_utc()
        updated = await self.bookings_repo.resolve_user_penalties(
            user_id=user_id, actor_id=principal.user_id, now=now
        )
        if not updated:
            raise ConflictError("У пользователя нет нерешённых штрафов")
        self._audit(
            principal,
            action="booking.penalties_resolve_user",
            entity_type="user",
            entity_id=user_id,
            payload={"resolved_rows": len(updated)},
        )
        await self.session.commit()
        logger.info("Админ снял штрафы пользователя %s (строк: %s)", user_id, len(updated))
        return len(updated)

    async def bulk_update_past_bookings(
        self,
        principal: UserPrincipal,
        *,
        status: BookingStatus,
        date_to: date | None = None,
    ) -> tuple[int, int]:
        """Массово переводит прошедшие подтверждённые брони в новый статус."""
        if status not in ATTENDANCE_STATUSES:
            raise ValidationError("Массовый разбор поддерживает completed, no_show и no_pay")
        now = now_utc()
        rows = await self.bookings_repo.list_past_confirmed(now=now, date_to=date_to)
        if not rows:
            return 0, 0

        grouped: dict[uuid.UUID, list[Booking]] = {}
        for row in rows:
            grouped.setdefault(row.group_id, []).append(row)

        values: dict[str, Any] = {"status": status}
        if status in PENALTY_STATUSES:
            values.update(
                penalty_points=1,
                penalty_resolved=False,
                penalty_resolved_at=None,
                penalty_resolved_by_id=None,
            )
        else:
            values.update(
                penalty_points=0,
                penalty_resolved=False,
                penalty_resolved_at=None,
                penalty_resolved_by_id=None,
            )

        for group_rows in grouped.values():
            await self.bookings_repo.set_status_many(
                [row.id for row in group_rows], values=values, now=now
            )
            self._add_outbox(
                "booking_status_changed",
                group_rows,
                court_name=group_rows[0].court.name if group_rows[0].court else None,
                status_message=(
                    "Администратор изменил статус вашей брони: "
                    f"{_STATUS_LABELS.get(status, status.value)}."
                ),
            )

        self._audit(
            principal,
            action="booking.bulk_status",
            entity_type="booking",
            entity_id=None,
            payload={
                "status": status.value,
                "date_to": date_to.isoformat() if date_to else None,
                "updated": len(rows),
                "groups": len(grouped),
            },
        )
        await self.session.commit()
        logger.info(
            "Массовый разбор броней: status=%s updated=%s groups=%s",
            status.value,
            len(rows),
            len(grouped),
        )
        return len(rows), len(grouped)

    async def create_manual_booking(
        self,
        principal: UserPrincipal,
        *,
        court_id: uuid.UUID,
        business_date: date,
        slot_starts: list[datetime],
        user_id: uuid.UUID,
        user_name: str | None = None,
        user_email: str | None = None,
        promo_code: str | None = None,
        admin_note: str | None = None,
    ) -> list[Booking]:
        """Ручное подтверждённое бронирование от имени администратора.

        День может быть ещё не открыт — админ обходит это правило, но не может
        бронировать прошедшее время.
        """
        from app.services.bookings import MAX_SLOTS_PER_BOOKING  # локально: без цикла

        now = now_utc()
        court = await self.courts_repo.get(court_id)
        if court is None:
            raise NotFoundError("Корт не найден")
        if business_date < club_today():
            raise ValidationError("Нельзя бронировать прошедшую дату")
        slots = _normalize_slots(business_date, slot_starts)
        if len(slots) > MAX_SLOTS_PER_BOOKING:
            raise ValidationError(f"Не более {MAX_SLOTS_PER_BOOKING} слотов за операцию")
        if slots[0] <= now:
            raise ValidationError("Нельзя бронировать уже начавшийся слот")

        resolver = await self.pricing_service.build_resolver(court_id)
        price_infos = [resolver.resolve(start, business_date) for start in slots]
        base_prices = [info.price for info in price_infos]
        promo_app: PromoApplication = await self.promo_service.prepare(
            promo_code, base_prices, business_date
        )
        promo = promo_app.promo
        if promo is not None and not await self.promo_repo.consume_one(promo.id):
            raise ConflictError("Промокод больше не действует")

        await self.bookings_repo.expire_stale_for_slots(court_id, slots, now)
        conflicts = await self.bookings_repo.find_active_conflicts(court_id, slots)
        if conflicts:
            raise ConflictError(
                "Некоторые слоты уже заняты",
                details={"slots": [c.slot_start.isoformat() for c in conflicts]},
            )

        group_id = uuid.uuid4()
        slot_ends = {start: end for start, end in _generate_slots(business_date)}
        rows: list[Booking] = []
        for index, start in enumerate(slots):
            base = base_prices[index]
            discount = promo_app.discounts[index]
            rows.append(
                Booking(
                    group_id=group_id,
                    court_id=court_id,
                    user_id=user_id,
                    user_name=user_name,
                    user_email=user_email,
                    created_by_id=principal.user_id,
                    created_by_role=principal.role.value,
                    business_date=business_date,
                    slot_start=start,
                    slot_end=slot_ends[start],
                    status=BookingStatus.CONFIRMED,
                    base_price=base,
                    discount_amount=discount,
                    final_price=base - discount,
                    currency=price_infos[index].currency,
                    promo_code_id=promo.id if promo else None,
                    admin_note=admin_note,
                    source=BookingSource.ADMIN,
                    is_confirmed=True,
                )
            )

        self._audit(
            principal,
            action="booking.manual_create",
            entity_type="booking",
            entity_id=group_id,
            payload={"user_id": str(user_id), "court_id": str(court_id),
                     "date": business_date.isoformat(), "slots": [s.isoformat() for s in slots]},
        )
        self._add_outbox("booking_confirmed", rows, court_name=court.name)
        try:
            await self.bookings_repo.create_many(rows)
            await self.session.commit()
        except IntegrityError as exc:
            await self.session.rollback()
            raise ConflictError("Некоторые слоты только что заняли") from exc
        logger.info("Админ создал бронь %s (%s слотов)", group_id, len(rows))
        return rows

    async def block_slots(
        self,
        principal: UserPrincipal,
        *,
        court_id: uuid.UUID,
        business_date: date,
        slot_starts: list[datetime],
        reason: str | None = None,
    ) -> list[Booking]:
        """Закрывает/резервирует слоты админом (без пользователя и оплаты)."""
        now = now_utc()
        court = await self.courts_repo.get(court_id)
        if court is None:
            raise NotFoundError("Корт не найден")
        slots = _normalize_slots(business_date, slot_starts)
        if slots[0] <= now:
            raise ValidationError("Нельзя закрыть уже начавшийся слот")

        await self.bookings_repo.expire_stale_for_slots(court_id, slots, now)
        conflicts = await self.bookings_repo.find_active_conflicts(court_id, slots)
        if conflicts:
            raise ConflictError(
                "Некоторые слоты уже заняты",
                details={"slots": [c.slot_start.isoformat() for c in conflicts]},
            )

        group_id = uuid.uuid4()
        slot_ends = {start: end for start, end in _generate_slots(business_date)}
        rows = [
            Booking(
                group_id=group_id,
                court_id=court_id,
                user_id=None,
                created_by_id=principal.user_id,
                created_by_role=principal.role.value,
                business_date=business_date,
                slot_start=start,
                slot_end=slot_ends[start],
                status=BookingStatus.BLOCKED,
                base_price=ZERO,
                discount_amount=ZERO,
                final_price=ZERO,
                currency=settings.club_currency,
                admin_note=reason,
                source=BookingSource.ADMIN,
            )
            for start in slots
        ]
        self._audit(
            principal,
            action="booking.block",
            entity_type="booking",
            entity_id=group_id,
            payload={"court_id": str(court_id), "date": business_date.isoformat(),
                     "slots": [s.isoformat() for s in slots], "reason": reason},
        )
        try:
            await self.bookings_repo.create_many(rows)
            await self.session.commit()
        except IntegrityError as exc:
            await self.session.rollback()
            raise ConflictError("Некоторые слоты только что заняли") from exc
        logger.info("Админ закрыл слоты %s (%s шт.)", group_id, len(rows))
        return rows

    async def unblock(self, principal: UserPrincipal, booking_id: uuid.UUID) -> Booking:
        """Снимает админский блок слота."""
        booking = await self.bookings_repo.get(booking_id)
        if booking is None:
            raise NotFoundError("Бронирование не найдено")
        if booking.status != BookingStatus.BLOCKED:
            raise ConflictError("Этот слот не является админским блоком")
        updated = await self.bookings_repo.update_fields(
            booking_id,
            values={
                "status": BookingStatus.CANCELLED,
                "cancelled_by_id": principal.user_id,
                "cancelled_by_role": principal.role.value,
                "cancelled_at": now_utc(),
                "cancel_reason": "admin unblock",
            },
            now=now_utc(),
        )
        self._audit(
            principal,
            action="booking.unblock",
            entity_type="booking",
            entity_id=booking_id,
        )
        await self.session.commit()
        logger.info("Админ снял блок %s", booking_id)
        return updated  # type: ignore[return-value]

    # ------------------------------------------------------------------
    # Дни
    # ------------------------------------------------------------------
    async def list_days(
        self,
        *,
        date_from: date | None = None,
        date_to: date | None = None,
    ):
        """План открытия дней на период (по умолчанию — текущее окно)."""
        today = club_today()
        start = date_from or today
        end = date_to or today + timedelta(days=settings.booking_horizon_days)
        return await self.day_service.list_range(start, end)

    async def open_day(self, principal: UserPrincipal, business_date: date):
        """Ручное открытие дня."""
        self._audit(
            principal,
            action="day.open",
            entity_type="booking_day",
            entity_id=business_date.isoformat(),
        )
        return await self.day_service.set_manual(
            business_date, is_open=True, admin_id=principal.user_id
        )

    async def close_day(self, principal: UserPrincipal, business_date: date):
        """Ручное закрытие дня."""
        self._audit(
            principal,
            action="day.close",
            entity_type="booking_day",
            entity_id=business_date.isoformat(),
        )
        return await self.day_service.set_manual(
            business_date, is_open=False, admin_id=principal.user_id
        )

    # ------------------------------------------------------------------
    # Служебное
    # ------------------------------------------------------------------
    def _add_outbox(
        self,
        event_type: str,
        rows: list[Booking],
        *,
        court_name: str | None,
        status_message: str | None = None,
    ) -> None:
        """Кладёт уведомление об операции в outbox (в той же транзакции)."""
        if not rows:
            return
        first = rows[0]
        payload = {
            "group_id": str(first.group_id),
            "court_id": str(first.court_id),
            "court_name": court_name,
            "business_date": first.business_date.isoformat(),
            "user": {
                "id": str(first.user_id) if first.user_id else None,
                "name": first.user_name,
                "email": first.user_email,
                # ИЗМЕНЕНО: прежняя копия в outbox не содержала chat_id пользователя.
                "telegram_chat_id": first.user_telegram_chat_id,
            },
            "slots": [
                {
                    "booking_id": str(row.id),
                    "slot_start": row.slot_start.isoformat(),
                    "slot_end": row.slot_end.isoformat(),
                    "price": str(row.final_price),
                }
                for row in rows
            ],
            "total_price": str(sum((row.final_price for row in rows), ZERO)),
            "currency": first.currency,
        }
        if status_message:
            payload["status_message"] = status_message
        self.session.add(
            NotificationOutbox(
                event_type=event_type,
                aggregate_id=str(first.group_id),
                payload=payload,
            )
        )


def _jsonable(values: dict[str, Any]) -> dict[str, Any]:
    """Приводит значения к JSON-совместимому виду для аудита."""
    result: dict[str, Any] = {}
    for key, value in values.items():
        if isinstance(value, (date, datetime)):
            result[key] = value.isoformat()
        elif isinstance(value, Decimal):
            result[key] = str(value)
        elif isinstance(value, uuid.UUID):
            result[key] = str(value)
        elif hasattr(value, "value"):  # enum
            result[key] = value.value
        else:
            result[key] = value
    return result


def _normalize_slots(business_date: date, slot_starts: list[datetime]) -> list[datetime]:
    """Проверяет слоты админской операции (та же сетка, что у пользователя)."""
    allowed = {start for start, _ in _generate_slots(business_date)}
    normalized: list[datetime] = []
    seen: set[datetime] = set()
    for raw in slot_starts:
        if raw.tzinfo is None:
            raise ValidationError("Время слота должно содержать часовой пояс")
        moment = raw.astimezone(now_utc().tzinfo)
        if moment not in allowed:
            raise ValidationError(
                "Слот не принадлежит выбранному рабочему дню",
                details={"slot": raw.isoformat()},
            )
        if moment not in seen:
            seen.add(moment)
            normalized.append(moment)
    if not normalized:
        raise ValidationError("Не выбрано ни одного слота")
    return sorted(normalized)


def _generate_slots(business_date: date):
    """Локальная обёртка генератора слотов (импорт на уровне модуля не нужен)."""
    from app.utils.datetime_utils import generate_slots

    return generate_slots(business_date)
