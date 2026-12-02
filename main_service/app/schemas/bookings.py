"""Pydantic-схемы броней, доступности и админских операций."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.models import BookingSource, BookingStatus, PaymentStatus


class SlotOut(BaseModel):
    """Слот карты доступности."""

    model_config = ConfigDict(from_attributes=True)

    slot_start: datetime
    slot_end: datetime
    status: str
    price: Decimal
    currency: str
    is_bookable: bool
    is_mine: bool
    booking_id: uuid.UUID | None = None
    group_id: uuid.UUID | None = None


class DayAvailabilityOut(BaseModel):
    """Доступность корта на рабочий день."""

    model_config = ConfigDict(from_attributes=True)

    court_id: uuid.UUID
    court_name: str
    business_date: date
    day_status: str
    is_open: bool
    opens_at: datetime | None
    slots: list[SlotOut]


class HoldRequest(BaseModel):
    """Запрос холда на выбранные слоты."""

    court_id: uuid.UUID
    business_date: date
    slots: list[datetime] = Field(min_length=1, max_length=8)
    promo_code: str | None = Field(default=None, max_length=50)

    @field_validator("slots")
    @classmethod
    def slots_must_have_timezone(cls, value: list[datetime]) -> list[datetime]:
        """Требуем ISO 8601 с часовым поясом, чтобы исключить сдвиги времени."""
        if any(slot.tzinfo is None for slot in value):
            raise ValueError("Каждый слот должен содержать часовой пояс (ISO 8601)")
        return value


class BookingOut(BaseModel):
    """Бронь одного слота."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    group_id: uuid.UUID
    court_id: uuid.UUID
    court_name: str | None = None
    user_id: uuid.UUID | None
    user_name: str | None
    user_email: str | None
    business_date: date
    slot_start: datetime
    slot_end: datetime
    status: BookingStatus
    base_price: Decimal
    discount_amount: Decimal
    final_price: Decimal
    currency: str
    is_confirmed: bool
    is_paid: bool
    payment_status: PaymentStatus
    hold_expires_at: datetime | None
    admin_note: str | None
    source: BookingSource
    created_by_role: str
    created_at: datetime
    updated_at: datetime
    cancelled_at: datetime | None
    cancel_reason: str | None
    # Пользователь видит только факт снятия штрафа, но не его количество.
    penalty_resolved: bool = False

    @classmethod
    def from_model(cls, booking) -> "BookingOut":
        """Собирает схему из ORM-объекта, безопасно читая связанный корт."""
        # relationship может быть не загружен (например, после UPDATE...
        # RETURNING) — тогда имя корта остаётся None, без lazy-load запроса.
        court = booking.__dict__.get("court")
        payload = {
            "id": booking.id,
            "group_id": booking.group_id,
            "court_id": booking.court_id,
            "court_name": court.name if court else None,
            "user_id": booking.user_id,
            "user_name": booking.user_name,
            "user_email": booking.user_email,
            "business_date": booking.business_date,
            "slot_start": booking.slot_start,
            "slot_end": booking.slot_end,
            "status": booking.status,
            "base_price": booking.base_price,
            "discount_amount": booking.discount_amount,
            "final_price": booking.final_price,
            "currency": booking.currency,
            "is_confirmed": booking.is_confirmed,
            "is_paid": booking.is_paid,
            "payment_status": booking.payment_status,
            "hold_expires_at": booking.hold_expires_at,
            "admin_note": booking.admin_note,
            "source": booking.source,
            "created_by_role": booking.created_by_role,
            "created_at": booking.created_at,
            "updated_at": booking.updated_at,
            "cancelled_at": booking.cancelled_at,
            "cancel_reason": booking.cancel_reason,
            "penalty_resolved": booking.penalty_resolved,
        }
        return cls(**payload)


class AdminBookingOut(BookingOut):
    """Бронь для админки: дополнительно скрытый штрафной счётчик."""

    penalty_points: int = 0
    penalty_resolved_at: datetime | None = None
    penalty_resolved_by_id: uuid.UUID | None = None

    @classmethod
    def from_model(cls, booking) -> "AdminBookingOut":
        """Собирает админскую схему из ORM-объекта."""
        base = BookingOut.from_model(booking)
        return cls(
            **base.model_dump(),
            penalty_points=booking.penalty_points,
            penalty_resolved_at=booking.penalty_resolved_at,
            penalty_resolved_by_id=booking.penalty_resolved_by_id,
        )


class HoldResponse(BaseModel):
    """Результат создания холдов."""

    group_id: uuid.UUID
    expires_at: datetime
    total_price: Decimal
    total_discount: Decimal
    currency: str
    bookings: list[BookingOut]


class GroupResponse(BaseModel):
    """Сводка по группе броней."""

    group_id: uuid.UUID
    status: str
    total_price: Decimal
    currency: str
    expires_at: datetime | None
    bookings: list[BookingOut]


class CancelRequest(BaseModel):
    """Отмена выбранных слотов."""

    booking_ids: list[uuid.UUID] = Field(min_length=1)
    reason: str | None = Field(default=None, max_length=500)


class CancelResponse(BaseModel):
    """Результат отмены."""

    cancelled: list[BookingOut]


class MyBookingsOut(BaseModel):
    """Предстоящие брони пользователя."""

    items: list[BookingOut]
    total: int
    limit: int
    offset: int


class AdminBookingUpdate(BaseModel):
    """Поля, которые админ может менять у брони."""

    admin_note: str | None = None
    is_paid: bool | None = None
    payment_status: PaymentStatus | None = None
    is_confirmed: bool | None = None
    user_name: str | None = Field(default=None, max_length=200)
    user_email: str | None = Field(default=None, max_length=255)
    # ИЗМЕНЕНО: админ может вручную завершить бронь или отметить неявку/неоплату.
    status: BookingStatus | None = None


class BulkBookingStatusRequest(BaseModel):
    """Массовый перевод прошедших подтверждённых броней."""

    status: BookingStatus
    date_to: date | None = None

    @field_validator("status")
    @classmethod
    def attendance_status_only(cls, value: BookingStatus) -> BookingStatus:
        """Массово можно ставить только completed/no_show/no_pay."""
        allowed = {BookingStatus.COMPLETED, BookingStatus.NO_SHOW, BookingStatus.NO_PAY}
        if value not in allowed:
            raise ValueError("Допустимы только completed, no_show и no_pay")
        return value


class BulkBookingStatusOut(BaseModel):
    """Результат массового разбора броней."""

    updated: int
    groups: int


class ManualBookingCreate(BaseModel):
    """Ручное бронирование администратором."""

    court_id: uuid.UUID
    business_date: date
    slots: list[datetime] = Field(min_length=1, max_length=8)
    user_id: uuid.UUID
    user_name: str | None = Field(default=None, max_length=200)
    user_email: str | None = Field(default=None, max_length=255)
    promo_code: str | None = Field(default=None, max_length=50)
    admin_note: str | None = None

    @field_validator("slots")
    @classmethod
    def slots_must_have_timezone(cls, value: list[datetime]) -> list[datetime]:
        """Требуем часовой пояс у каждого слота."""
        if any(slot.tzinfo is None for slot in value):
            raise ValueError("Каждый слот должен содержать часовой пояс (ISO 8601)")
        return value


class BlockSlotsRequest(BaseModel):
    """Закрытие/резервирование слотов администратором."""

    court_id: uuid.UUID
    business_date: date
    slots: list[datetime] = Field(min_length=1, max_length=8)
    reason: str | None = Field(default=None, max_length=500)

    @field_validator("slots")
    @classmethod
    def slots_must_have_timezone(cls, value: list[datetime]) -> list[datetime]:
        """Требуем часовой пояс у каждого слота."""
        if any(slot.tzinfo is None for slot in value):
            raise ValueError("Каждый слот должен содержать часовой пояс (ISO 8601)")
        return value


class AdminBookingsOut(BaseModel):
    """Страница броней для админки."""

    items: list[AdminBookingOut]
    total: int
    limit: int
    offset: int
