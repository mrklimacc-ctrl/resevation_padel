"""Репозиторий тарифов (price_rules)."""

from __future__ import annotations

import uuid
from datetime import date, time

from sqlalchemy import case, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import PriceRule
from app.repositories.base import BaseRepository


class PriceRulesRepository(BaseRepository):
    """Чтение и изменение тарифных правил, подбор актуальной цены."""

    def __init__(self, session: AsyncSession) -> None:
        """Инициализирует репозиторий тарифов."""
        super().__init__(session)

    async def list(
        self,
        *,
        court_id: uuid.UUID | None = None,
        active_only: bool = False,
    ) -> list[PriceRule]:
        """Возвращает тарифы (опционально только для корта/активные)."""
        stmt = select(PriceRule).order_by(PriceRule.weekday, PriceRule.start_time)
        if court_id is not None:
            stmt = stmt.where(
                (PriceRule.court_id == court_id) | (PriceRule.court_id.is_(None))
            )
        if active_only:
            stmt = stmt.where(PriceRule.is_active.is_(True))
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def get(self, rule_id: uuid.UUID) -> PriceRule | None:
        """Ищет тариф по id."""
        result = await self.session.execute(select(PriceRule).where(PriceRule.id == rule_id))
        return result.scalar_one_or_none()

    async def find_price(
        self,
        *,
        court_id: uuid.UUID,
        weekday: int,
        slot_time: time,
        business_date: date,
    ) -> PriceRule | None:
        """Подбирает самое специфичное действующее правило для слота.

        Приоритет: правило конкретного корта → общее правило; затем более
        поздний ``valid_from``; затем более свежее по ``created_at``.
        """
        stmt = (
            select(PriceRule)
            .where(
                PriceRule.is_active.is_(True),
                PriceRule.weekday == weekday,
                PriceRule.start_time <= slot_time,
                PriceRule.end_time > slot_time,
                (PriceRule.valid_from.is_(None)) | (PriceRule.valid_from <= business_date),
                (PriceRule.valid_to.is_(None)) | (PriceRule.valid_to >= business_date),
                (PriceRule.court_id == court_id) | (PriceRule.court_id.is_(None)),
            )
            .order_by(
                # 0 — правило корта, 1 — общее.
                case((PriceRule.court_id == court_id, 0), else_=1),
                PriceRule.valid_from.desc().nullslast(),
                PriceRule.created_at.desc(),
            )
            .limit(1)
        )
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def create(self, rule: PriceRule) -> PriceRule:
        """Добавляет тариф."""
        self.session.add(rule)
        await self.session.flush()
        return rule

    async def delete(self, rule: PriceRule) -> None:
        """Удаляет тариф."""
        await self.session.delete(rule)
        await self.session.flush()
