"""Демо-наполнение основного сервиса (только для development).

Создаёт два корта, базовые тарифы по дням недели и промокод PADEL10.
Идемпотентно: повторный запуск ничего не дублирует.
"""

from __future__ import annotations

import logging
from datetime import time
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Court, PriceRule, PromoCode

logger = logging.getLogger(__name__)

# Тарифы (лари) за 30-минутный слот для будней/пятницы/выходных:
# ночь (00–08), день (08–17), вечер (17–00). Максимум 40 за слот =
# 80 GEL/час, как согласовано с заказчиком. Точные правила админ меняет
# в панели, здесь только демо-наполнение для нового окружения.
_PRICE_TABLE: dict[int, tuple[int, int, int]] = {
    0: (20, 30, 40),  # пн
    1: (20, 30, 40),
    2: (20, 30, 40),
    3: (20, 30, 40),
    4: (20, 35, 40),  # пт
    5: (25, 35, 40),  # сб
    6: (25, 35, 40),  # вс
}

_BANDS = (
    (time(0, 0), time(8, 0), 0),
    (time(8, 0), time(17, 0), 1),
    (time(17, 0), time(23, 59), 2),
)


async def bootstrap_demo_data(session: AsyncSession) -> None:
    """Создаёт демо-корты, тарифы и промокод, если их ещё нет."""
    courts = (await session.execute(select(Court))).scalars().all()
    if not courts:
        session.add_all(
            [
                Court(name="Корт А", description="Центральный корт с трибуной", sort_order=1),
                Court(name="Корт Б", description="Тренировочный корт", sort_order=2),
            ]
        )
        await session.flush()
        logger.info("Демо-данные: созданы корты Корт А и Корт Б")

    rules = (await session.execute(select(PriceRule))).scalars().all()
    if not rules:
        new_rules: list[PriceRule] = []
        for weekday, (night, day, evening) in _PRICE_TABLE.items():
            prices = (night, day, evening)
            for start, end, price_index in _BANDS:
                new_rules.append(
                    PriceRule(
                        court_id=None,
                        weekday=weekday,
                        start_time=start,
                        end_time=end,
                        price=Decimal(prices[price_index]),
                        currency="GEL",
                        is_active=True,
                    )
                )
        session.add_all(new_rules)
        logger.info("Демо-данные: создано тарифов — %s", len(new_rules))

    promo = (
        await session.execute(select(PromoCode).where(PromoCode.code == "PADEL10"))
    ).scalar_one_or_none()
    if promo is None:
        session.add(
            PromoCode(
                code="PADEL10",
                description="Скидка 10% на первую бронь",
                discount_type="percent",
                discount_value=Decimal("10"),
                max_uses=100,
                is_active=True,
            )
        )
        logger.info("Демо-данные: создан промокод PADEL10")

    await session.commit()
