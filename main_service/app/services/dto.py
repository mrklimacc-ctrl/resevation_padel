"""DTO сервисного слоя (результаты, не привязанные к HTTP-схемам)."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal

from app.models import Booking


@dataclass(slots=True)
class SlotView:
    """Один слот в карте доступности."""

    slot_start: datetime
    slot_end: datetime
    status: str  # free | held | booked | blocked | past | closed
    price: Decimal
    currency: str
    is_bookable: bool
    is_mine: bool = False
    booking_id: uuid.UUID | None = None
    group_id: uuid.UUID | None = None


@dataclass(slots=True)
class DayAvailability:
    """Карта доступности корта на рабочий день."""

    court_id: uuid.UUID
    court_name: str
    business_date: date
    day_status: str  # open | scheduled | closed | past | out_of_horizon | no_plan
    is_open: bool
    opens_at: datetime | None
    slots: list[SlotView] = field(default_factory=list)


@dataclass(slots=True)
class HoldResult:
    """Результат создания холдов на слоты."""

    group_id: uuid.UUID
    bookings: list[Booking]
    expires_at: datetime
    total_price: Decimal
    total_discount: Decimal
    currency: str


@dataclass(slots=True)
class GroupSummary:
    """Сводка по группе броней (для страницы бронирования/оплаты)."""

    group_id: uuid.UUID
    bookings: list[Booking]
    total_price: Decimal
    currency: str
    status: str
    expires_at: datetime | None


@dataclass(slots=True)
class PriceInfo:
    """Цена слота с источником (для логов и отладки)."""

    price: Decimal
    currency: str
    rule_id: uuid.UUID | None


@dataclass(slots=True)
class PromoApplication:
    """Результат применения промокода к набору слотов."""

    promo: object | None
    discounts: list[Decimal]
    total_discount: Decimal
    description: str | None = None
