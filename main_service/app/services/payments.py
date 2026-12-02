"""Платёжные операции-заглушки и приём вебхука от payment-сервиса.

Реальный провайдер подключается позже; контракт вебхука уже зафиксирован:
``payment_id`` (внутренний id транзакции), ``external_id``, ``status``,
``amount``, ``currency``. Обработчик идемпотентен по ``external_id``.
"""

from __future__ import annotations

import logging
import uuid
from decimal import Decimal
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    Booking,
    BookingStatus,
    NotificationOutbox,
    PaymentStatus,
    PaymentTransaction,
    PaymentTransactionStatus,
)
from app.repositories.bookings import BookingsRepository
from app.repositories.payments import PaymentTransactionsRepository
from app.security.tokens import UserPrincipal
from app.services.dto import GroupSummary
from app.services.exceptions import BadRequestError, ConflictError, ForbiddenError, NotFoundError, ValidationError
from app.utils.datetime_utils import now_utc

logger = logging.getLogger(__name__)

ACTIVE_PAYABLE_STATUSES = (BookingStatus.HELD, BookingStatus.CONFIRMED)


class PaymentService:
    """Создание платёжных намерений и обработка результата оплаты."""

    def __init__(
        self,
        session: AsyncSession,
        bookings_repo: BookingsRepository,
        payments_repo: PaymentTransactionsRepository,
    ) -> None:
        """Принимает репозитории."""
        self.session = session
        self.bookings_repo = bookings_repo
        self.payments_repo = payments_repo

    async def create_intent(
        self,
        principal: UserPrincipal,
        group_id: uuid.UUID,
    ) -> tuple[PaymentTransaction, Decimal]:
        """Создаёт платёжное намерение на сумму активных слотов группы.

        Реальный платёж выполняет payment-сервис; здесь фиксируется транзакция
        со статусом ``pending``, чтобы вебхук было с чем сверять.
        """
        rows = await self.bookings_repo.list_group(group_id)
        if not rows:
            raise NotFoundError("Бронирование не найдено")
        if not principal.is_admin and any(row.user_id != principal.user_id for row in rows):
            raise ForbiddenError("Бронирование принадлежит другому пользователю")

        active = [row for row in rows if row.status in ACTIVE_PAYABLE_STATUSES]
        if not active:
            raise ConflictError("Нет активных слотов для оплаты")
        amount = sum((row.final_price for row in active), Decimal("0.00"))
        if amount <= Decimal("0.00"):
            raise ValidationError("Сумма к оплате равна нулю — оплата не требуется")

        transaction = PaymentTransaction(
            booking_group_id=group_id,
            user_id=active[0].user_id,
            amount=amount,
            currency=active[0].currency,
            status=PaymentTransactionStatus.PENDING,
            provider="stub",
            payload={
                "slots": [str(row.id) for row in active],
                "group_id": str(group_id),
            },
        )
        await self.payments_repo.create(transaction)
        await self.session.commit()
        logger.info("Создано платёжное намерение %s на сумму %s", transaction.id, amount)
        return transaction, amount

    async def handle_webhook(self, payload: dict[str, Any]) -> PaymentTransaction:
        """Применяет результат оплаты от payment-сервиса.

        Проверки: транзакция существует, сумма совпадает, статус допустим.
        Повторный успешный вебхук возвращает транзакцию без дублей.
        """
        external_id = str(payload.get("external_id") or "").strip()
        if not external_id:
            raise BadRequestError("Не передан external_id")

        transaction = await self.payments_repo.get_by_external_id(external_id)
        if transaction is not None and transaction.status == PaymentTransactionStatus.SUCCEEDED:
            logger.info("Повторный вебхук по уже успешной транзакции %s — пропуск", transaction.id)
            return transaction

        payment_id_raw = payload.get("payment_id")
        if transaction is None:
            if not payment_id_raw:
                raise NotFoundError("Платёжная транзакция не найдена")
            try:
                payment_id = uuid.UUID(str(payment_id_raw))
            except ValueError as exc:
                raise BadRequestError("Некорректный payment_id") from exc
            transaction = await self.payments_repo.get(payment_id)
            if transaction is None:
                raise NotFoundError("Платёжная транзакция не найдена")

        amount_raw = payload.get("amount")
        if amount_raw is None:
            raise BadRequestError("Не передана сумма платежа")
        try:
            amount = Decimal(str(amount_raw))
        except Exception as exc:  # noqa: BLE001
            raise BadRequestError("Некорректная сумма платежа") from exc
        if amount != Decimal(transaction.amount):
            raise BadRequestError(
                "Сумма платежа не совпадает с намерением",
                details={"expected": str(transaction.amount), "received": str(amount)},
            )

        status_raw = str(payload.get("status", "")).lower()
        if status_raw in {"succeeded", "success", "paid"}:
            new_status = PaymentTransactionStatus.SUCCEEDED
        elif status_raw in {"failed", "failure", "declined"}:
            new_status = PaymentTransactionStatus.FAILED
        else:
            raise BadRequestError("Неизвестный статус платежа")

        transaction.status = new_status
        transaction.external_id = external_id
        transaction.payload = {**(transaction.payload or {}), "webhook": payload}
        await self.session.flush()

        rows: list[Booking] = []
        if new_status == PaymentTransactionStatus.SUCCEEDED:
            rows = await self.bookings_repo.set_payment(
                transaction.booking_group_id,
                is_paid=True,
                payment_status=PaymentStatus.PAID,
                payment_id=external_id,
                now=now_utc(),
            )
            event_type = "payment_succeeded"
        else:
            rows = await self.bookings_repo.set_payment(
                transaction.booking_group_id,
                is_paid=False,
                payment_status=PaymentStatus.FAILED,
                payment_id=external_id,
                now=now_utc(),
            )
            event_type = "payment_failed"

        if rows:
            self._add_payment_event(event_type, rows)
        await self.session.commit()
        logger.info(
            "Вебхук оплаты: transaction_id=%s status=%s slots=%s",
            transaction.id,
            new_status.value,
            len(rows),
        )
        return transaction

    async def refund_group(self, principal: UserPrincipal, group_id: uuid.UUID) -> GroupSummary:
        """Оформляет возврат по группе (пока — ручная админская операция)."""
        if not principal.is_admin:
            raise ForbiddenError("Возврат может оформить только администратор")
        transactions = await self.payments_repo.list_by_group(group_id)
        succeeded = [t for t in transactions if t.status == PaymentTransactionStatus.SUCCEEDED]
        if not succeeded:
            raise ConflictError("По этой брони нет успешных платежей")
        for transaction in succeeded:
            transaction.status = PaymentTransactionStatus.REFUNDED
        rows = await self.bookings_repo.set_payment(
            group_id,
            is_paid=False,
            payment_status=PaymentStatus.REFUNDED,
            payment_id=None,
            now=now_utc(),
            statuses=(BookingStatus.CONFIRMED, BookingStatus.HELD),
        )
        if rows:
            self._add_payment_event("payment_refunded", rows)
        await self.session.commit()
        return GroupSummary(
            group_id=group_id,
            bookings=rows,
            total_price=sum((row.final_price for row in rows), Decimal("0.00")),
            currency=rows[0].currency if rows else "GEL",
            status="refunded",
            expires_at=None,
        )

    def _add_payment_event(self, event_type: str, rows: list[Booking]) -> None:
        """Добавляет событие об оплате в outbox (в текущей транзакции)."""
        first = rows[0]
        self.session.add(
            NotificationOutbox(
                event_type=event_type,
                aggregate_id=str(first.group_id),
                payload={
                    "group_id": str(first.group_id),
                    "user": {
                        "id": str(first.user_id) if first.user_id else None,
                        "name": first.user_name,
                        "email": first.user_email,
                    },
                    "total_price": str(sum((row.final_price for row in rows), Decimal("0.00"))),
                    "currency": first.currency,
                },
            )
        )
