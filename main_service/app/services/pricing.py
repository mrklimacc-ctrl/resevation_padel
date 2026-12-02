"""Расчёт цен по тарифным правилам.

Правила загружаются один раз на запрос (``PriceResolver``), а применение
к каждому слоту происходит в памяти — это дешевле, чем 34 запроса к БД
на одну карту доступности.
"""

from __future__ import annotations

import logging
import uuid
from datetime import date, datetime
from decimal import Decimal

from app.config import settings
from app.models import PriceRule
from app.repositories.price_rules import PriceRulesRepository
from app.services.dto import PriceInfo
from app.utils.datetime_utils import local_time_of

logger = logging.getLogger(__name__)

ZERO = Decimal("0.00")


class PriceResolver:
    """Применяет загруженный набор правил к конкретным слотам."""

    def __init__(self, rules: list[PriceRule], court_id: uuid.UUID) -> None:
        """Сохраняет правила и id корта для приоритизации."""
        self.rules = rules
        self.court_id = court_id

    def resolve(self, slot_start: datetime, business_date: date) -> PriceInfo:
        """Возвращает цену слота по самому специфичному правилу.

        Приоритет: правило корта → общее; затем более поздний ``valid_from``;
        затем более новое правило. Если правил нет — используется цена по
        умолчанию (не ноль), чтобы слот не стал бесплатным из-за ошибки в
        тарифах. 40 GEL за 30 минут = 80 GEL/час.
        """
        local_dt = slot_start.astimezone(settings.club_tz)
        weekday = local_dt.weekday()
        slot_time = local_time_of(slot_start)

        candidates: list[PriceRule] = []
        for rule in self.rules:
            if not rule.is_active or rule.weekday != weekday:
                continue
            if not (rule.start_time <= slot_time < rule.end_time):
                continue
            if rule.valid_from and business_date < rule.valid_from:
                continue
            if rule.valid_to and business_date > rule.valid_to:
                continue
            if rule.court_id is not None and rule.court_id != self.court_id:
                continue
            candidates.append(rule)

        if not candidates:
            logger.warning(
                "Не найден тариф для слота: court_id=%s, slot=%s — применяю цену по умолчанию %s",
                self.court_id,
                slot_start.isoformat(),
                settings.default_slot_price,
            )
            return PriceInfo(
                price=Decimal(settings.default_slot_price),
                currency=settings.club_currency,
                rule_id=None,
            )

        def sort_key(rule: PriceRule) -> tuple:
            """Ключ приоритета: корт важнее, затем свежесть правила."""
            return (
                0 if rule.court_id == self.court_id else 1,
                -(rule.valid_from or date.min).toordinal(),
                -(rule.created_at.timestamp() if rule.created_at else 0.0),
            )

        best = min(candidates, key=sort_key)
        return PriceInfo(price=Decimal(best.price), currency=best.currency, rule_id=best.id)


class PricingService:
    """Загружает тарифы и рассчитывает стоимость набора слотов."""

    def __init__(self, price_rules_repo: PriceRulesRepository) -> None:
        """Принимает репозиторий тарифов."""
        self.price_rules_repo = price_rules_repo

    async def build_resolver(self, court_id: uuid.UUID) -> PriceResolver:
        """Загружает активные правила корта и общие правила."""
        rules = await self.price_rules_repo.list(court_id=court_id, active_only=True)
        return PriceResolver(rules, court_id)

    @staticmethod
    def total(prices: list[PriceInfo]) -> tuple[Decimal, str]:
        """Суммирует цены и возвращает (итог, валюта первого слота)."""
        if not prices:
            return ZERO, settings.club_currency
        total = sum((p.price for p in prices), ZERO)
        return total, prices[0].currency


__all__ = ["PriceResolver", "PricingService"]
