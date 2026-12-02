"""Pydantic-схемы платежей и внутренних вебхуков."""

from __future__ import annotations

import uuid
from decimal import Decimal

from pydantic import BaseModel, Field


class PaymentIntentOut(BaseModel):
    """Платёжное намерение для передачи в payment-сервис."""

    payment_id: uuid.UUID
    amount: Decimal
    currency: str
    status: str
    provider: str


class PaymentWebhookIn(BaseModel):
    """Результат оплаты от payment-сервиса."""

    payment_id: str | None = None
    external_id: str = Field(min_length=1, max_length=100)
    status: str
    amount: Decimal
    currency: str | None = None


class NotificationCallbackIn(BaseModel):
    """Результат доставки уведомления от notification-сервиса."""

    event_id: str
    delivery_status: str
    error: str | None = None
