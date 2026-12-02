"""Скидки и промокоды.

Проценты и фиксированные скидки распределяются по слотам пропорционально
их базовой цене. Итоговая сумма скидки округляется до копейки, остаток
от округления добавляется к последнему слоту — сумма строк всегда совпадает
с рассчитанной скидкой.
"""

from __future__ import annotations

from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from app.models import DiscountType, PromoCode
from app.repositories.promo_codes import PromoCodesRepository
from app.services.dto import PromoApplication
from app.services.exceptions import ValidationError

ZERO = Decimal("0.00")
CENT = Decimal("0.01")


def _money(value: Decimal) -> Decimal:
    """Округляет денежное значение до копейки (half-up)."""
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


class PromoService:
    """Проверка промокода и расчёт скидки по слотам."""

    def __init__(self, promo_repo: PromoCodesRepository) -> None:
        """Принимает репозиторий промокодов."""
        self.promo_repo = promo_repo

    async def prepare(
        self,
        code: str | None,
        base_prices: list[Decimal],
        business_date: date,
    ) -> PromoApplication:
        """Проверяет промокод и возвращает скидку по каждому слоту.

        Если код не передан — возвращает нулевую скидку. Ошибки (код не
        найден, истёк, лимит исчерпан) — ``ValidationError`` (422).
        """
        if not code:
            return PromoApplication(
                promo=None,
                discounts=[ZERO for _ in base_prices],
                total_discount=ZERO,
            )

        promo = await self.promo_repo.get_by_code(code)
        if promo is None:
            raise ValidationError("Промокод не найден")
        if not await self.promo_repo.is_valid_on(promo, business_date):
            raise ValidationError("Промокод истёк или больше не действует")

        discounts = self._calculate(promo, base_prices)
        total = sum(discounts, ZERO)
        return PromoApplication(
            promo=promo,
            discounts=discounts,
            total_discount=total,
            description=promo.description,
        )

    def _calculate(self, promo: PromoCode, base_prices: list[Decimal]) -> list[Decimal]:
        """Распределяет скидку промокода по слотам."""
        if not base_prices:
            return []
        total_base = sum(base_prices, ZERO)
        if total_base <= ZERO:
            return [ZERO for _ in base_prices]

        value = Decimal(promo.discount_value)
        if promo.discount_type == DiscountType.PERCENT:
            return [_money(min(base * value / Decimal("100"), base)) for base in base_prices]

        # Фиксированная скидка: не больше общей стоимости, распределяем
        # пропорционально базовой цене слота.
        target = min(value, total_base)
        if target <= ZERO:
            return [ZERO for _ in base_prices]

        discounts = [
            _money(min(base / total_base * target, base))
            for base in base_prices
        ]
        # Компенсируем погрешность округления последним слотом, чтобы сумма
        # строк точно равнялась target (в пределах базовой цены слота).
        diff = _money(target - sum(discounts, ZERO))
        if diff != ZERO:
            for index in range(len(discounts) - 1, -1, -1):
                candidate = min(max(discounts[index] + diff, ZERO), base_prices[index])
                actual_diff = candidate - discounts[index]
                discounts[index] = candidate
                diff = _money(diff - actual_diff)
                if diff == ZERO:
                    break
        return discounts
