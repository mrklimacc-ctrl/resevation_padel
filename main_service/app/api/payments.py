"""Платёжные эндпоинты пользователя (заглушка провайдера)."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from app.api.deps import get_current_principal
from app.schemas.payments import PaymentIntentOut
from app.security.tokens import UserPrincipal
from app.services.container import ServiceContainer, get_container

router = APIRouter(prefix="/payments", tags=["payments"])


class PaymentIntentRequest(BaseModel):
    """Запрос на создание платёжного намерения."""

    group_id: uuid.UUID


class PaymentTransactionOut(BaseModel):
    """Платёжная транзакция для отображения в интерфейсе."""

    id: uuid.UUID
    booking_group_id: uuid.UUID
    amount: str
    currency: str
    status: str
    provider: str
    external_id: str | None


@router.post("/intent", response_model=PaymentIntentOut, summary="Создать платёжное намерение")
async def create_intent(
    payload: PaymentIntentRequest,
    principal: UserPrincipal = Depends(get_current_principal),
    container: ServiceContainer = Depends(get_container),
) -> PaymentIntentOut:
    """Создаёт транзакцию ``pending``; оплату эмулирует payment-сервис."""
    transaction, _amount = await container.payment_service.create_intent(
        principal, payload.group_id
    )
    return PaymentIntentOut(
        payment_id=transaction.id,
        amount=transaction.amount,
        currency=transaction.currency,
        status=transaction.status.value,
        provider=transaction.provider,
    )


@router.get(
    "/group/{group_id}",
    response_model=list[PaymentTransactionOut],
    summary="История платежей по группе",
)
async def group_payments(
    group_id: uuid.UUID,
    principal: UserPrincipal = Depends(get_current_principal),
    container: ServiceContainer = Depends(get_container),
) -> list[PaymentTransactionOut]:
    """Показывает все попытки оплаты по бронированию."""
    # Проверяем право доступа к группе через сервис броней.
    await container.booking_service.get_group(principal, group_id)
    transactions = await container.payments_repo.list_by_group(group_id)
    return [
        PaymentTransactionOut(
            id=item.id,
            booking_group_id=item.booking_group_id,
            amount=str(item.amount),
            currency=item.currency,
            status=item.status.value,
            provider=item.provider,
            external_id=item.external_id,
        )
        for item in transactions
    ]
