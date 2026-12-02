"""Тесты доступности и админских операций."""

from __future__ import annotations

import pytest
from sqlalchemy import select

from app.api.admin import admin_block_slots, admin_manual_booking
from app.models import Booking, BookingStatus, NotificationOutbox
from app.schemas.bookings import BlockSlotsRequest, ManualBookingCreate
from tests.conftest import (
    count_active_bookings,
    midday_slot,
    seed_court,
    seed_open_day,
    seed_price_rule,
    tomorrow,
)


@pytest.mark.asyncio
async def test_availability_shows_statuses(container, user_principal) -> None:
    """Карта дня показывает свободные и занятые слоты с ценами."""
    business_date = tomorrow()
    court = await seed_court(container.session)
    await seed_open_day(container.session, business_date)
    await seed_price_rule(container.session, business_date, court_id=court.id, price="75")

    slot = midday_slot(business_date)
    await container.booking_service.hold_slots(
        user_principal, court_id=court.id, business_date=business_date, slot_starts=[slot]
    )

    day = await container.availability_service.get_day(
        court.id, business_date, viewer_id=user_principal.user_id, viewer_role=user_principal.role
    )
    assert day.day_status == "open"
    assert len(day.slots) == 34
    busy = [item for item in day.slots if item.slot_start == slot][0]
    assert busy.status == "held"
    assert busy.is_mine is True
    assert busy.is_bookable is False
    free = [item for item in day.slots if item.status == "free"][0]
    assert free.price == 75
    assert free.is_bookable is True


@pytest.mark.asyncio
async def test_closed_day_not_bookable(container) -> None:
    """Закрытый день отдаёт статус closed и слоты не бронируются."""
    business_date = tomorrow()
    court = await seed_court(container.session)
    await seed_open_day(container.session, business_date, is_open=False, closes=True)

    day = await container.availability_service.get_day(court.id, business_date)
    assert day.day_status == "closed"
    assert all(not slot.is_bookable for slot in day.slots)


@pytest.mark.asyncio
async def test_admin_block_and_unblock(container, admin_principal, user_principal) -> None:
    """Админ закрывает слот, пользователь не может его занять, затем блок снимается."""
    business_date = tomorrow()
    court = await seed_court(container.session)
    await seed_open_day(container.session, business_date)
    await seed_price_rule(container.session, business_date, court_id=court.id)
    slot = midday_slot(business_date)

    blocked = await container.admin_service.block_slots(
        admin_principal,
        court_id=court.id,
        business_date=business_date,
        slot_starts=[slot],
        reason="технические работы",
    )
    assert blocked[0].status == BookingStatus.BLOCKED

    from app.services.exceptions import ConflictError

    with pytest.raises(ConflictError):
        await container.booking_service.hold_slots(
            user_principal, court_id=court.id, business_date=business_date, slot_starts=[slot]
        )

    await container.admin_service.unblock(admin_principal, blocked[0].id)
    hold = await container.booking_service.hold_slots(
        user_principal, court_id=court.id, business_date=business_date, slot_starts=[slot]
    )
    assert hold.group_id is not None
    assert await count_active_bookings(container.session, court.id) == 1


@pytest.mark.asyncio
async def test_admin_manual_booking_creates_confirmed(container, admin_principal) -> None:
    """Ручная бронь админа сразу confirmed и пишет уведомление/аудит."""
    business_date = tomorrow()
    court = await seed_court(container.session)
    await seed_open_day(container.session, business_date)
    await seed_price_rule(container.session, business_date, court_id=court.id)

    user_id = __import__("uuid").uuid4()
    rows = await container.admin_service.create_manual_booking(
        admin_principal,
        court_id=court.id,
        business_date=business_date,
        slot_starts=[midday_slot(business_date)],
        user_id=user_id,
        user_name="Клиент Телефоном",
        user_email="client@example.com",
        admin_note="бронь по звонку",
    )
    assert len(rows) == 1
    assert rows[0].status == BookingStatus.CONFIRMED
    assert rows[0].source.value == "admin"

    events = (await container.session.execute(select(NotificationOutbox))).scalars().all()
    assert len(events) == 1
    assert events[0].event_type == "booking_confirmed"

    # Аудит тоже в той же транзакции — можно проверить через список.
    audit = await container.admin_service.list_audit()
    assert any(item.action == "booking.manual_create" for item in audit)


@pytest.mark.asyncio
async def test_admin_update_booking_payment_flags(container, admin_principal) -> None:
    """Флаг оплаты синхронизирует payment_status и пишется в аудит."""
    business_date = tomorrow()
    court = await seed_court(container.session)
    await seed_open_day(container.session, business_date)
    await seed_price_rule(container.session, business_date, court_id=court.id)
    hold = await container.booking_service.hold_slots(
        admin_principal,
        court_id=court.id,
        business_date=business_date,
        slot_starts=[midday_slot(business_date)],
    )
    booking_id = hold.bookings[0].id

    updated = await container.admin_service.update_booking(
        admin_principal, booking_id, {"is_paid": True}
    )
    assert updated.is_paid is True
    assert updated.payment_status.value == "paid"

    refreshed = (
        await container.session.execute(select(Booking).where(Booking.id == booking_id))
    ).scalar_one()
    assert refreshed.is_paid is True


@pytest.mark.asyncio
async def test_admin_slot_endpoints_accept_schema_field_name(
    container, admin_principal
) -> None:
    """API-эндпоинты принимают поле `slots` и передают его в сервис.

    Регрессия: сервис ожидает `slot_starts`, а Pydantic-схема отдаёт `slots`,
    из-за чего ручная бронь и блокировка падали с TypeError.
    """
    business_date = tomorrow()
    court = await seed_court(container.session)
    await seed_open_day(container.session, business_date)
    await seed_price_rule(container.session, business_date, court_id=court.id)
    slot = midday_slot(business_date)

    blocked = await admin_block_slots(
        BlockSlotsRequest(
            court_id=court.id,
            business_date=business_date,
            slots=[slot],
            reason="турнир",
        ),
        principal=admin_principal,
        container=container,
    )
    assert len(blocked) == 1
    assert blocked[0].status == BookingStatus.BLOCKED

    manual_slot = midday_slot(business_date, 2)
    created = await admin_manual_booking(
        ManualBookingCreate(
            court_id=court.id,
            business_date=business_date,
            slots=[manual_slot],
            user_id=__import__("uuid").uuid4(),
            user_name="Клиент Телефоном",
            user_email="client@example.com",
        ),
        principal=admin_principal,
        container=container,
    )
    assert len(created) == 1
    assert created[0].status == BookingStatus.CONFIRMED
