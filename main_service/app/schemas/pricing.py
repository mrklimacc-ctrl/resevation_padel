"""Pydantic-схемы тарифов и промокодов."""

from __future__ import annotations

import uuid
from datetime import date, datetime, time
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field

from app.models import DiscountType


class PriceRuleOut(BaseModel):
    """Тарифное правило."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    court_id: uuid.UUID | None
    weekday: int
    start_time: time
    end_time: time
    price: Decimal
    currency: str
    is_active: bool
    valid_from: date | None
    valid_to: date | None
    created_at: datetime
    updated_at: datetime


class PriceRuleCreate(BaseModel):
    """Создание тарифа."""

    court_id: uuid.UUID | None = None
    weekday: int = Field(ge=0, le=6)
    start_time: time
    end_time: time
    price: Decimal = Field(ge=0)
    currency: str = Field(default="GEL", min_length=3, max_length=3)
    is_active: bool = True
    valid_from: date | None = None
    valid_to: date | None = None


class PriceRuleUpdate(BaseModel):
    """Частичное обновление тарифа."""

    court_id: uuid.UUID | None = None
    weekday: int | None = Field(default=None, ge=0, le=6)
    start_time: time | None = None
    end_time: time | None = None
    price: Decimal | None = Field(default=None, ge=0)
    currency: str | None = Field(default=None, min_length=3, max_length=3)
    is_active: bool | None = None
    valid_from: date | None = None
    valid_to: date | None = None


class PromoCodeOut(BaseModel):
    """Промокод."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    code: str
    description: str | None
    discount_type: DiscountType
    discount_value: Decimal
    valid_from: date | None
    valid_to: date | None
    max_uses: int | None
    used_count: int
    is_active: bool
    created_at: datetime
    updated_at: datetime


class PromoCodeCreate(BaseModel):
    """Создание промокода."""

    code: str = Field(min_length=1, max_length=50)
    description: str | None = Field(default=None, max_length=2000)
    discount_type: DiscountType
    discount_value: Decimal = Field(gt=0)
    valid_from: date | None = None
    valid_to: date | None = None
    max_uses: int | None = Field(default=None, ge=1)
    is_active: bool = True


class PromoCodeUpdate(BaseModel):
    """Частичное обновление промокода."""

    code: str | None = Field(default=None, min_length=1, max_length=50)
    description: str | None = Field(default=None, max_length=2000)
    discount_type: DiscountType | None = None
    discount_value: Decimal | None = Field(default=None, gt=0)
    valid_from: date | None = None
    valid_to: date | None = None
    max_uses: int | None = Field(default=None, ge=1)
    is_active: bool | None = None
