"""Репозиторий промокодов."""

from __future__ import annotations

import uuid
from datetime import date

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import PromoCode
from app.repositories.base import BaseRepository


class PromoCodesRepository(BaseRepository):
    """Операции с промокодами и атомарный расход лимита использований."""

    def __init__(self, session: AsyncSession) -> None:
        """Инициализирует репозиторий промокодов."""
        super().__init__(session)

    async def list(self, *, active_only: bool = False) -> list[PromoCode]:
        """Возвращает промокоды в стабильном порядке."""
        stmt = select(PromoCode).order_by(PromoCode.created_at.desc())
        if active_only:
            stmt = stmt.where(PromoCode.is_active.is_(True))
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def get(self, promo_id: uuid.UUID) -> PromoCode | None:
        """Ищет промокод по id."""
        result = await self.session.execute(select(PromoCode).where(PromoCode.id == promo_id))
        return result.scalar_one_or_none()

    async def get_by_code(self, code: str, *, for_update: bool = False) -> PromoCode | None:
        """Ищет промокод по коду (код хранится в верхнем регистре)."""
        stmt = select(PromoCode).where(PromoCode.code == code.strip().upper())
        if for_update:
            stmt = stmt.with_for_update()
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def create(self, promo: PromoCode) -> PromoCode:
        """Создаёт промокод."""
        self.session.add(promo)
        await self.session.flush()
        return promo

    async def delete(self, promo: PromoCode) -> None:
        """Удаляет промокод (использованные ссылки в бронях станут NULL)."""
        await self.session.delete(promo)
        await self.session.flush()

    async def is_valid_on(self, promo: PromoCode, on_date: date) -> bool:
        """Проверяет срок действия и лимит использований.

        Проверка неатомарна (лимит может кончиться параллельно) — точный
        расход выполняет ``consume_one`` в транзакции подтверждения брони.
        """
        if not promo.is_active:
            return False
        if promo.valid_from and on_date < promo.valid_from:
            return False
        if promo.valid_to and on_date > promo.valid_to:
            return False
        if promo.max_uses is not None and promo.used_count >= promo.max_uses:
            return False
        return True

    async def consume_one(self, promo_id: uuid.UUID) -> bool:
        """Атомарно увеличивает счётчик использований.

        Возвращает False, если лимит уже исчерпан (UPDATE не затронул строку).
        Вызывается внутри транзакции подтверждения брони.
        """
        stmt = (
            update(PromoCode)
            .where(
                PromoCode.id == promo_id,
                PromoCode.is_active.is_(True),
                (PromoCode.max_uses.is_(None)) | (PromoCode.used_count < PromoCode.max_uses),
            )
            .values(used_count=PromoCode.used_count + 1)
            .returning(PromoCode.id)
        )
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none() is not None
