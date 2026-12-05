"""Админские эндпоинты: корты, тарифы, промокоды, брони, блоки, дни, аудит."""

from __future__ import annotations

import uuid
from datetime import date

from fastapi import APIRouter, Depends, Query, Response

from app.api.deps import current_admin
from app.models import BookingStatus
from app.schemas.bookings import (
    AdminBookingOut,
    AdminBookingUpdate,
    AdminBookingsOut,
    BlockSlotsRequest,
    BulkBookingStatusOut,
    BulkBookingStatusRequest,
    ManualBookingCreate,
)
from app.schemas.common import AuditOut
from app.schemas.courts import CourtCreate, CourtOut, CourtUpdate
from app.schemas.days import DayOpeningOut, DaysOut
from app.schemas.notifications import (
    NotificationCopyListOut,
    NotificationCopyOut,
    NotificationCopyUpdate,
)
from app.schemas.pricing import (
    PriceRuleCreate,
    PriceRuleOut,
    PriceRuleUpdate,
    PromoCodeCreate,
    PromoCodeOut,
    PromoCodeUpdate,
)
from app.security.tokens import UserPrincipal
from app.services.container import ServiceContainer, get_container

router = APIRouter(prefix="/admin", tags=["admin"])

# Единая зависимость администратора для всех маршрутов.
AdminUser = Depends(current_admin)


def _booking_out(booking) -> AdminBookingOut:
    """Сериализует бронь в админскую схему ответа."""
    return AdminBookingOut.from_model(booking)


def _days_out(items) -> DaysOut:
    """Сериализует список планов открытия."""
    return DaysOut(items=[DayOpeningOut.model_validate(item) for item in items])


# ----------------------------------------------------------------------
# Корты
# ----------------------------------------------------------------------
@router.get("/courts", response_model=list[CourtOut], summary="Все корты (админ)")
async def admin_courts(
    include_inactive: bool = Query(default=True),
    _: UserPrincipal = AdminUser,
    container: ServiceContainer = Depends(get_container),
) -> list[CourtOut]:
    """Список кортов; по умолчанию включая неактивные."""
    courts = await container.admin_service.list_courts(include_inactive=include_inactive)
    return [CourtOut.model_validate(court) for court in courts]


@router.post("/courts", response_model=CourtOut, status_code=201, summary="Создать корт")
async def admin_create_court(
    payload: CourtCreate,
    principal: UserPrincipal = AdminUser,
    container: ServiceContainer = Depends(get_container),
) -> CourtOut:
    """Создаёт корт."""
    court = await container.admin_service.create_court(
        principal, **payload.model_dump()
    )
    return CourtOut.model_validate(court)


@router.patch("/courts/{court_id}", response_model=CourtOut, summary="Изменить корт")
async def admin_update_court(
    court_id: uuid.UUID,
    payload: CourtUpdate,
    principal: UserPrincipal = AdminUser,
    container: ServiceContainer = Depends(get_container),
) -> CourtOut:
    """Частично обновляет корт."""
    court = await container.admin_service.update_court(
        principal, court_id, payload.model_dump(exclude_unset=True)
    )
    return CourtOut.model_validate(court)


@router.delete("/courts/{court_id}", status_code=204, summary="Удалить корт")
async def admin_delete_court(
    court_id: uuid.UUID,
    principal: UserPrincipal = AdminUser,
    container: ServiceContainer = Depends(get_container),
) -> Response:
    """Удаляет корт без истории броней."""
    await container.admin_service.delete_court(principal, court_id)
    return Response(status_code=204)


# ----------------------------------------------------------------------
# Тарифы
# ----------------------------------------------------------------------
@router.get("/price-rules", response_model=list[PriceRuleOut], summary="Все тарифы")
async def admin_price_rules(
    court_id: uuid.UUID | None = Query(default=None),
    _: UserPrincipal = AdminUser,
    container: ServiceContainer = Depends(get_container),
) -> list[PriceRuleOut]:
    """Список тарифов (включая неактивные)."""
    rules = await container.admin_service.list_price_rules(court_id=court_id)
    return [PriceRuleOut.model_validate(rule) for rule in rules]


@router.post("/price-rules", response_model=PriceRuleOut, status_code=201, summary="Создать тариф")
async def admin_create_price_rule(
    payload: PriceRuleCreate,
    principal: UserPrincipal = AdminUser,
    container: ServiceContainer = Depends(get_container),
) -> PriceRuleOut:
    """Создаёт тарифное правило."""
    rule = await container.admin_service.create_price_rule(
        principal, **payload.model_dump()
    )
    return PriceRuleOut.model_validate(rule)


@router.patch("/price-rules/{rule_id}", response_model=PriceRuleOut, summary="Изменить тариф")
async def admin_update_price_rule(
    rule_id: uuid.UUID,
    payload: PriceRuleUpdate,
    principal: UserPrincipal = AdminUser,
    container: ServiceContainer = Depends(get_container),
) -> PriceRuleOut:
    """Частично обновляет тариф."""
    rule = await container.admin_service.update_price_rule(
        principal, rule_id, payload.model_dump(exclude_unset=True)
    )
    return PriceRuleOut.model_validate(rule)


@router.delete("/price-rules/{rule_id}", status_code=204, summary="Удалить тариф")
async def admin_delete_price_rule(
    rule_id: uuid.UUID,
    principal: UserPrincipal = AdminUser,
    container: ServiceContainer = Depends(get_container),
) -> Response:
    """Удаляет тариф."""
    await container.admin_service.delete_price_rule(principal, rule_id)
    return Response(status_code=204)


# ----------------------------------------------------------------------
# Промокоды
# ----------------------------------------------------------------------
@router.get("/promo-codes", response_model=list[PromoCodeOut], summary="Все промокоды")
async def admin_promo_codes(
    _: UserPrincipal = AdminUser,
    container: ServiceContainer = Depends(get_container),
) -> list[PromoCodeOut]:
    """Список промокодов."""
    promos = await container.admin_service.list_promo_codes()
    return [PromoCodeOut.model_validate(promo) for promo in promos]


@router.post("/promo-codes", response_model=PromoCodeOut, status_code=201, summary="Создать промокод")
async def admin_create_promo(
    payload: PromoCodeCreate,
    principal: UserPrincipal = AdminUser,
    container: ServiceContainer = Depends(get_container),
) -> PromoCodeOut:
    """Создаёт промокод."""
    promo = await container.admin_service.create_promo_code(
        principal, **payload.model_dump()
    )
    return PromoCodeOut.model_validate(promo)


@router.patch("/promo-codes/{promo_id}", response_model=PromoCodeOut, summary="Изменить промокод")
async def admin_update_promo(
    promo_id: uuid.UUID,
    payload: PromoCodeUpdate,
    principal: UserPrincipal = AdminUser,
    container: ServiceContainer = Depends(get_container),
) -> PromoCodeOut:
    """Частично обновляет промокод."""
    promo = await container.admin_service.update_promo_code(
        principal, promo_id, payload.model_dump(exclude_unset=True)
    )
    return PromoCodeOut.model_validate(promo)


@router.delete("/promo-codes/{promo_id}", status_code=204, summary="Удалить промокод")
async def admin_delete_promo(
    promo_id: uuid.UUID,
    principal: UserPrincipal = AdminUser,
    container: ServiceContainer = Depends(get_container),
) -> Response:
    """Удаляет промокод."""
    await container.admin_service.delete_promo_code(principal, promo_id)
    return Response(status_code=204)


# ----------------------------------------------------------------------
# Брони
# ----------------------------------------------------------------------
@router.get("/bookings", response_model=AdminBookingsOut, summary="Брони с фильтрами")
async def admin_bookings(
    _: UserPrincipal = AdminUser,
    container: ServiceContainer = Depends(get_container),
    date_from: date | None = Query(default=None),
    date_to: date | None = Query(default=None),
    court_id: uuid.UUID | None = Query(default=None),
    statuses: list[BookingStatus] | None = Query(default=None, alias="status"),
    user_id: uuid.UUID | None = Query(default=None),
    group_id: uuid.UUID | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> AdminBookingsOut:
    """Список броней для админ-панели с фильтрами и пагинацией."""
    items, total = await container.admin_service.list_bookings(
        date_from=date_from,
        date_to=date_to,
        court_id=court_id,
        statuses=statuses,
        user_id=user_id,
        group_id=group_id,
        limit=limit,
        offset=offset,
    )
    return AdminBookingsOut(
        items=[_booking_out(row) for row in items],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.post(
    "/bookings/manual",
    response_model=list[AdminBookingOut],
    status_code=201,
    summary="Ручное бронирование",
)
async def admin_manual_booking(
    payload: ManualBookingCreate,
    principal: UserPrincipal = AdminUser,
    container: ServiceContainer = Depends(get_container),
) -> list[AdminBookingOut]:
    """Создаёт подтверждённую бронь от имени администратора."""
    # Схема приходит с полем `slots`, а сервис принимает `slot_starts`,
    # поэтому переименовываем аргумент явно.
    data = payload.model_dump()
    slot_starts = data.pop("slots")
    rows = await container.admin_service.create_manual_booking(
        principal, slot_starts=slot_starts, **data
    )
    return [_booking_out(row) for row in rows]


@router.post(
    "/bookings/bulk-status",
    response_model=BulkBookingStatusOut,
    summary="Массово разобрать прошедшие брони",
)
async def admin_bulk_status(
    payload: BulkBookingStatusRequest,
    principal: UserPrincipal = AdminUser,
    container: ServiceContainer = Depends(get_container),
) -> BulkBookingStatusOut:
    """Переводит прошедшие подтверждённые брони в completed/no_show/no_pay."""
    updated, groups = await container.admin_service.bulk_update_past_bookings(
        principal, status=payload.status, date_to=payload.date_to
    )
    return BulkBookingStatusOut(updated=updated, groups=groups)


@router.post(
    "/bookings/{booking_id}/resolve-penalty",
    response_model=AdminBookingOut,
    summary="Снять штраф по группе брони",
)
async def admin_resolve_penalty(
    booking_id: uuid.UUID,
    principal: UserPrincipal = AdminUser,
    container: ServiceContainer = Depends(get_container),
) -> AdminBookingOut:
    """Снимает скрытый штраф no_show/no_pay по всей группе."""
    row = await container.admin_service.resolve_penalty(principal, booking_id)
    return _booking_out(row)


@router.post(
    "/users/{user_id}/resolve-penalties",
    summary="Снять все штрафы пользователя",
)
async def admin_resolve_user_penalties(
    user_id: uuid.UUID,
    principal: UserPrincipal = AdminUser,
    container: ServiceContainer = Depends(get_container),
) -> dict:
    """Снимает все нерешённые штрафы пользователя."""
    resolved = await container.admin_service.resolve_user_penalties(principal, user_id)
    return {"resolved_rows": resolved}


@router.post(
    "/blocks",
    response_model=list[AdminBookingOut],
    status_code=201,
    summary="Закрыть/зарезервировать слоты",
)
async def admin_block_slots(
    payload: BlockSlotsRequest,
    principal: UserPrincipal = AdminUser,
    container: ServiceContainer = Depends(get_container),
) -> list[AdminBookingOut]:
    """Создаёт админский блок на выбранные слоты."""
    # Аналогично ручной брони: схема называет поле `slots`.
    data = payload.model_dump()
    slot_starts = data.pop("slots")
    rows = await container.admin_service.block_slots(
        principal, slot_starts=slot_starts, **data
    )
    return [_booking_out(row) for row in rows]


@router.delete("/blocks/{booking_id}", response_model=AdminBookingOut, summary="Снять блок")
async def admin_unblock(
    booking_id: uuid.UUID,
    principal: UserPrincipal = AdminUser,
    container: ServiceContainer = Depends(get_container),
) -> AdminBookingOut:
    """Снимает админский блок слота."""
    row = await container.admin_service.unblock(principal, booking_id)
    return _booking_out(row)


@router.get("/bookings/{booking_id}", response_model=AdminBookingOut, summary="Бронь по id (админ)")
async def admin_booking(
    booking_id: uuid.UUID,
    _: UserPrincipal = AdminUser,
    container: ServiceContainer = Depends(get_container),
) -> AdminBookingOut:
    """Подробности любой брони."""
    row = await container.admin_service.get_booking(booking_id)
    return _booking_out(row)


@router.patch("/bookings/{booking_id}", response_model=AdminBookingOut, summary="Изменить бронь")
async def admin_update_booking(
    booking_id: uuid.UUID,
    payload: AdminBookingUpdate,
    principal: UserPrincipal = AdminUser,
    container: ServiceContainer = Depends(get_container),
) -> AdminBookingOut:
    """Правит заметку, признаки оплаты/подтверждения и снапшот пользователя."""
    row = await container.admin_service.update_booking(
        principal, booking_id, payload.model_dump(exclude_unset=True)
    )
    return _booking_out(row)


# ----------------------------------------------------------------------
# Дни
# ----------------------------------------------------------------------
@router.get("/days", response_model=DaysOut, summary="План открытия дней")
async def admin_days(
    _: UserPrincipal = AdminUser,
    container: ServiceContainer = Depends(get_container),
    date_from: date | None = Query(default=None),
    date_to: date | None = Query(default=None),
) -> DaysOut:
    """Список планов открытия за период."""
    items = await container.admin_service.list_days(date_from=date_from, date_to=date_to)
    return _days_out(items)


@router.post("/days/{business_date}/open", response_model=DayOpeningOut, summary="Открыть день")
async def admin_open_day(
    business_date: date,
    principal: UserPrincipal = AdminUser,
    container: ServiceContainer = Depends(get_container),
) -> DayOpeningOut:
    """Ручное открытие дня для бронирования."""
    item = await container.admin_service.open_day(principal, business_date)
    return DayOpeningOut.model_validate(item)


@router.post("/days/{business_date}/close", response_model=DayOpeningOut, summary="Закрыть день")
async def admin_close_day(
    business_date: date,
    principal: UserPrincipal = AdminUser,
    container: ServiceContainer = Depends(get_container),
) -> DayOpeningOut:
    """Ручное закрытие дня (существующие брони сохраняются)."""
    item = await container.admin_service.close_day(principal, business_date)
    return DayOpeningOut.model_validate(item)


# ----------------------------------------------------------------------
# Архив уведомлений
# ----------------------------------------------------------------------
@router.get(
    "/notification-copies",
    response_model=NotificationCopyListOut,
    summary="Копии уведомлений",
)
async def admin_notification_copies(
    principal: UserPrincipal = AdminUser,
    container: ServiceContainer = Depends(get_container),
    is_read: bool | None = Query(default=None),
    event_type: str | None = Query(default=None, max_length=50),
    kind: str | None = Query(default=None, max_length=30),
    limit: int = Query(default=50, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> NotificationCopyListOut:
    """Отдаёт архив копий из отдельной notification-БД."""
    return await container.notification_admin_service.list_copies(
        principal,
        limit=limit,
        offset=offset,
        is_read=is_read,
        event_type=event_type,
        kind=kind,
    )


@router.get(
    "/notification-copies/{copy_id}",
    response_model=NotificationCopyOut,
    summary="Копия уведомления по id",
)
async def admin_notification_copy(
    copy_id: uuid.UUID,
    principal: UserPrincipal = AdminUser,
    container: ServiceContainer = Depends(get_container),
) -> NotificationCopyOut:
    """Отдаёт полный текст одной копии уведомления."""
    return await container.notification_admin_service.get_copy(principal, copy_id)


@router.patch(
    "/notification-copies/{copy_id}",
    response_model=NotificationCopyOut,
    summary="Отметить копию прочитанной",
)
async def admin_update_notification_copy(
    copy_id: uuid.UUID,
    payload: NotificationCopyUpdate,
    principal: UserPrincipal = AdminUser,
    container: ServiceContainer = Depends(get_container),
) -> NotificationCopyOut:
    """Меняет признак прочтения копии."""
    return await container.notification_admin_service.set_read(
        principal, copy_id, payload.is_read
    )


# ----------------------------------------------------------------------
# Аудит и платежи
# ----------------------------------------------------------------------
@router.get("/audit", response_model=list[AuditOut], summary="Журнал действий")
async def admin_audit(
    _: UserPrincipal = AdminUser,
    container: ServiceContainer = Depends(get_container),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> list[AuditOut]:
    """Последние действия администраторов."""
    items = await container.admin_service.list_audit(limit=limit, offset=offset)
    return [AuditOut.model_validate(item) for item in items]


@router.post(
    "/payments/{group_id}/refund",
    response_model=list[AdminBookingOut],
    summary="Оформить возврат по группе",
)
async def admin_refund(
    group_id: uuid.UUID,
    principal: UserPrincipal = AdminUser,
    container: ServiceContainer = Depends(get_container),
) -> list[AdminBookingOut]:
    """Помечает успешные платежи группы как возвращённые."""
    summary = await container.payment_service.refund_group(principal, group_id)
    return [_booking_out(row) for row in summary.bookings]
