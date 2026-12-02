"""Репозиторий платёжных транзакций-заглушек."""

from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import PaymentTransaction
from app.repositories.base import BaseRepository


class PaymentTransactionsRepository(BaseRepository):
    """Чтение и запись внутренних платёжных транзакций."""

    def __init__(self, session: AsyncSession) -> None:
        """Инициализирует репозиторий платежей."""
        super().__init__(session)

    async def get_by_external_id(self, external_id: str) -> PaymentTransaction | None:
        """Ищет транзакцию по id на стороне провайдера (идемпотентность вебхука)."""
        result = await self.session.execute(
            select(PaymentTransaction).where(PaymentTransaction.external_id == external_id)
        )
        return result.scalar_one_or_none()

    async def get(self, payment_id: uuid.UUID) -> PaymentTransaction | None:
        """Ищет транзакцию по внутреннему id."""
        result = await self.session.execute(
            select(PaymentTransaction).where(PaymentTransaction.id == payment_id)
        )
        return result.scalar_one_or_none()

    async def list_by_group(self, group_id: uuid.UUID) -> list[PaymentTransaction]:
        """Все транзакции по группе брони (для истории оплат)."""
        result = await self.session.execute(
            select(PaymentTransaction)
            .where(PaymentTransaction.booking_group_id == group_id)
            .order_by(PaymentTransaction.created_at.desc())
        )
        return list(result.scalars().all())

    async def create(self, transaction: PaymentTransaction) -> PaymentTransaction:
        """Создаёт транзакцию."""
        self.session.add(transaction)
        await self.session.flush()
        return transaction
