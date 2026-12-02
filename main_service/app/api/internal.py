"""Внутренние эндпоинты для payment- и notification-сервисов.

Эти маршруты НЕ публикуются через gateway. Они принимают только запросы
с корректной HMAC-подписью (общий секрет из .env).
"""

from __future__ import annotations

import json

from fastapi import APIRouter, Depends, Header, Request

from app.schemas.payments import NotificationCallbackIn, PaymentWebhookIn
from app.security.webhooks import verify_signature
from app.services.container import ServiceContainer, get_container
from app.services.exceptions import BadRequestError

router = APIRouter(prefix="/internal", tags=["internal"])


@router.post("/payments/webhook", summary="Вебхук об оплате (service-to-service)")
async def payment_webhook(
    request: Request,
    container: ServiceContainer = Depends(get_container),
    x_signature: str | None = Header(default=None, alias="X-Signature"),
) -> dict:
    """Принимает результат оплаты от payment-сервиса.

    Подпись проверяется по сырому телу запроса, затем данные валидируются
    Pydantic-схемой и передаются в сервисный слой.
    """
    body = await request.body()
    verify_signature(body, x_signature)
    try:
        payload = PaymentWebhookIn.model_validate(json.loads(body))
    except (json.JSONDecodeError, ValueError) as exc:
        raise BadRequestError("Некорректное тело вебхука") from exc
    transaction = await container.payment_service.handle_webhook(payload.model_dump())
    return {"ok": True, "transaction_id": str(transaction.id), "status": transaction.status.value}


@router.post("/notifications/callback", summary="Результат доставки уведомления")
async def notification_callback(
    request: Request,
    container: ServiceContainer = Depends(get_container),
    x_signature: str | None = Header(default=None, alias="X-Signature"),
) -> dict:
    """Принимает отчёт notification-сервиса об успехе/неудаче доставки."""
    body = await request.body()
    verify_signature(body, x_signature)
    try:
        payload = NotificationCallbackIn.model_validate(json.loads(body))
    except (json.JSONDecodeError, ValueError) as exc:
        raise BadRequestError("Некорректное тело callback") from exc
    await container.notification_callback.handle_callback(payload.model_dump())
    return {"ok": True}
