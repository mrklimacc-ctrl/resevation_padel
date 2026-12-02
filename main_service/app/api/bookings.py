"""Пользовательские эндпоинты бронирования (требуется авторизация)."""

from __future__ import annotations

import uuid
import logging
from typing import Annotated

from fastapi import APIRouter, Depends, Query

from app.api.deps import get_current_principal
from app.models import NotificationOutbox
from app.schemas.bookings import (
    BookingOut,
    CancelRequest,
    CancelResponse,
    GroupResponse,
    HoldRequest,
    HoldResponse,
    MyBookingsOut,
)
from app.security.tokens import UserPrincipal
from app.services.container import ServiceContainer, get_container

router = APIRouter(prefix="/bookings", tags=["bookings"])
logger = logging.getLogger(__name__)

# Алиас зависимости для читаемости сигнатур.
CurrentUser = Annotated[UserPrincipal, Depends(get_current_principal)]


def _booking_out(booking) -> BookingOut:
    """Сериализует ORM-бронь в схему ответа."""
    return BookingOut.from_model(booking)


@router.post(
    "/holds",
    response_model=HoldResponse,
    status_code=201,
    summary="Создать временный холд на слоты",
)
async def create_hold(
    payload: HoldRequest,
    principal: CurrentUser,
    container: ServiceContainer = Depends(get_container),
) -> HoldResponse:
    """Закрывает выбранные слоты на 15 минут (либо все, либо ни один)."""
    try:
        # Старая версия выполняла hold_slots без обработки ошибки и без outbox:
        # result = await container.booking_service.hold_slots(...)
        result = await container.booking_service.hold_slots(
            principal,
            court_id=payload.court_id,
            business_date=payload.business_date,
            slot_starts=payload.slots,
            promo_code=payload.promo_code,
        )
    except Exception as exc:
        # ИЗМЕНЕНО: ошибки попытки бронирования также попадают в outbox.
        # До этого endpoint сразу пробрасывал исключение из hold_slots.
        try:
            await container.session.rollback()
            container.session.add(
                NotificationOutbox(
                    event_type="booking_failed",
                    aggregate_id=f"failed:{principal.user_id}:{payload.court_id}:{payload.business_date}",
                    payload={
                        "court_id": str(payload.court_id),
                        "court_name": None,
                        "business_date": payload.business_date.isoformat(),
                        "user": {
                            "id": str(principal.user_id),
                            "name": principal.name,
                            "email": principal.email,
                            # ИЗМЕНЕНО: событие отказа раньше не адресовало Telegram.
                            "telegram_chat_id": principal.telegram_chat_id,
                        },
                        "slots": [slot.isoformat() for slot in payload.slots],
                        "currency": "GEL",
                        "failure_code": getattr(exc, "code", "internal_error"),
                        "user_message": getattr(
                            exc,
                            "message",
                            "Не удалось оформить бронь. Попробуйте выбрать другое время.",
                        ),
                    },
                )
            )
            await container.session.commit()
        except Exception:  # noqa: BLE001 — ошибка БД не должна подменять исходный ответ
            await container.session.rollback()
            logger.exception("Не удалось записать неуспешную попытку брони в outbox")
        raise
    return HoldResponse(
        group_id=result.group_id,
        expires_at=result.expires_at,
        total_price=result.total_price,
        total_discount=result.total_discount,
        currency=result.currency,
        bookings=[_booking_out(row) for row in result.bookings],
    )


@router.post(
    "/holds/{group_id}/confirm",
    response_model=GroupResponse,
    summary="Подтвердить бронь группы",
)
async def confirm_hold(
    group_id: uuid.UUID,
    principal: CurrentUser,
    container: ServiceContainer = Depends(get_container),
) -> GroupResponse:
    """Подтверждает все слоты группы (оплата и подтверждение — заглушки)."""
    summary = await container.booking_service.confirm_group(principal, group_id)
    return _group_out(summary)


@router.delete(
    "/holds/{group_id}",
    response_model=CancelResponse,
    summary="Досрочно освободить холд",
)
async def release_hold(
    group_id: uuid.UUID,
    principal: CurrentUser,
    container: ServiceContainer = Depends(get_container),
) -> CancelResponse:
    """Освобождает слоты, если пользователь передумал до подтверждения."""
    cancelled = await container.booking_service.release_hold(principal, group_id)
    return CancelResponse(cancelled=[_booking_out(row) for row in cancelled])


@router.get("/my", response_model=MyBookingsOut, summary="Мои предстоящие брони")
async def my_bookings(
    principal: CurrentUser,
    container: ServiceContainer = Depends(get_container),
    include_past: bool = Query(default=False, description="Показать и прошедшие брони"),
    limit: int = Query(default=100, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> MyBookingsOut:
    """Личный кабинет: по умолчанию только предстоящие брони."""
    items, total = await container.booking_service.get_my_bookings(
        principal, include_past=include_past, limit=limit, offset=offset
    )
    return MyBookingsOut(
        items=[_booking_out(row) for row in items],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/groups/{group_id}", response_model=GroupResponse, summary="Сводка по группе")
async def get_group(
    group_id: uuid.UUID,
    principal: CurrentUser,
    container: ServiceContainer = Depends(get_container),
) -> GroupResponse:
    """Возвращает все слоты операции (для страницы брони/оплаты)."""
    summary = await container.booking_service.get_group(principal, group_id)
    return _group_out(summary)


@router.post(
    "/groups/{group_id}/cancel",
    response_model=CancelResponse,
    summary="Отменить всю группу",
)
async def cancel_group(
    group_id: uuid.UUID,
    principal: CurrentUser,
    container: ServiceContainer = Depends(get_container),
    reason: str | None = Query(default=None, max_length=500),
) -> CancelResponse:
    """Отменяет все активные слоты группы."""
    cancelled = await container.booking_service.cancel_group(principal, group_id, reason=reason)
    return CancelResponse(cancelled=[_booking_out(row) for row in cancelled])


@router.post("/cancel", response_model=CancelResponse, summary="Отменить выбранные слоты")
async def cancel_bookings(
    payload: CancelRequest,
    principal: CurrentUser,
    container: ServiceContainer = Depends(get_container),
) -> CancelResponse:
    """Частичная отмена: отменяет только переданные строки броней."""
    cancelled = await container.booking_service.cancel_bookings(
        principal, payload.booking_ids, reason=payload.reason
    )
    return CancelResponse(cancelled=[_booking_out(row) for row in cancelled])


@router.get("/{booking_id}", response_model=BookingOut, summary="Бронь по id")
async def get_booking(
    booking_id: uuid.UUID,
    principal: CurrentUser,
    container: ServiceContainer = Depends(get_container),
) -> BookingOut:
    """Владелец или админ может получить подробности брони."""
    booking = await container.booking_service.get_booking(principal, booking_id)
    return _booking_out(booking)


def _group_out(summary) -> GroupResponse:
    """Сериализует сводку группы в схему ответа."""
    return GroupResponse(
        group_id=summary.group_id,
        status=summary.status,
        total_price=summary.total_price,
        currency=summary.currency,
        expires_at=summary.expires_at,
        bookings=[_booking_out(row) for row in summary.bookings],
    )
