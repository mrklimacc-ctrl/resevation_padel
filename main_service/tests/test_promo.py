"""Тесты цен и распределения скидок."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest

from app.models import DiscountType, PromoCode
from app.services.promo import PromoService

TBILISI = ZoneInfo("Asia/Tbilisi")
BASE_DATE = date(2026, 9, 8)  # вторник


class _FakePromoRepo:
    """Мини-заглушка репозитория промокодов для юнит-теста."""

    def __init__(self, promo: PromoCode) -> None:
        self.promo = promo

    async def get_by_code(self, code: str):
        return self.promo if code.upper() == self.promo.code else None

    async def is_valid_on(self, promo, on_date):
        return True


def _promo(discount_type: DiscountType, value: str) -> PromoCode:
    """Создаёт промокод без сохранения в БД."""
    return PromoCode(
        code="TEST",
        discount_type=discount_type,
        discount_value=Decimal(value),
        is_active=True,
    )


@pytest.mark.asyncio
async def test_percent_discount_distributed_by_slots() -> None:
    """10% распределяются по каждому слоту, сумма сходится."""
    service = PromoService(_FakePromoRepo(_promo(DiscountType.PERCENT, "10")))  # type: ignore[arg-type]
    application = await service.prepare("test", [Decimal("100"), Decimal("50")], BASE_DATE)
    assert application.discounts == [Decimal("10.00"), Decimal("5.00")]
    assert application.total_discount == Decimal("15.00")


@pytest.mark.asyncio
async def test_fixed_discount_capped_and_distributed() -> None:
    """Фиксированная скидка не больше суммы и распределяется пропорционально."""
    service = PromoService(_FakePromoRepo(_promo(DiscountType.FIXED, "1000")))  # type: ignore[arg-type]
    application = await service.prepare("test", [Decimal("60"), Decimal("40")], BASE_DATE)
    assert application.total_discount == Decimal("100.00")
    assert application.discounts == [Decimal("60.00"), Decimal("40.00")]


@pytest.mark.asyncio
async def test_fixed_discount_rounding_sums_exactly() -> None:
    """Остаток от округления компенсируется, сумма скидок точная."""
    service = PromoService(_FakePromoRepo(_promo(DiscountType.FIXED, "10")))  # type: ignore[arg-type]
    application = await service.prepare(
        "test", [Decimal("33.33"), Decimal("33.33"), Decimal("33.34")], BASE_DATE
    )
    assert application.total_discount == Decimal("10.00")
    assert sum(application.discounts) == Decimal("10.00")


@pytest.mark.asyncio
async def test_unknown_promo_rejected() -> None:
    """Неизвестный промокод даёт 422-совместимую ошибку."""
    service = PromoService(_FakePromoRepo(_promo(DiscountType.PERCENT, "10")))  # type: ignore[arg-type]
    from app.services.exceptions import ValidationError

    with pytest.raises(ValidationError):
        await service.prepare("NOPE", [Decimal("100")], BASE_DATE)
