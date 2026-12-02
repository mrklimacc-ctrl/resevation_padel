"""Интеграционные тесты бронирования на реальном PostgreSQL.

Главная проверка — отсутствие гонок: два параллельных холда на один слот
не могут оба завершиться успешно, и в БД остаётся ровно одна активная строка.
"""

from __future__ import annotations

import asyncio
import uuid

import pytest
from sqlalchemy import select

from app.database import SessionFactory
from app.models import Booking, BookingStatus, NotificationOutbox, PromoCode
from app.services.container import ServiceContainer
from app.services.exceptions import ConflictError
from app.utils.datetime_utils import generate_slots, now_utc
from tests.conftest import (
    count_active_bookings,
    midday_slot,
    seed_court,
    seed_open_day,
    seed_price_rule,
    seed_promo,
    tomorrow,
)


async def _prepare(container: ServiceContainer):
    """Готовит корт, открытый день и цену для бронирования."""
    business_date = tomorrow()
    court = await seed_court(container.session)
    await seed_open_day(container.session, business_date)
    await seed_price_rule(container.session, business_date, court_id=court.id)
    return court, business_date


@pytest.mark.asyncio
async def test_hold_confirm_and_partial_cancel(container, user_principal) -> None:
    """Полный цикл: холд двух слотов, подтверждение, частичная отмена."""
    court, business_date = await _prepare(container)
    slots = [midday_slot(business_date, 0), midday_slot(business_date, 1)]

    hold = await container.booking_service.hold_slots(
        user_principal,
        court_id=court.id,
        business_date=business_date,
        slot_starts=slots,
    )
    assert len(hold.bookings) == 2
    assert all(row.status == BookingStatus.HELD for row in hold.bookings)
    assert hold.total_price == 200
    assert hold.expires_at <= slots[0]

    confirmed = await container.booking_service.confirm_group(user_principal, hold.group_id)
    assert confirmed.status == "confirmed"
    assert all(row.status == BookingStatus.CONFIRMED for row in confirmed.bookings)

    # Событие уведомления создано в той же транзакции.
    events = (await container.session.execute(select(NotificationOutbox))).scalars().all()
    assert len(events) == 1
    assert events[0].event_type == "booking_confirmed"

    # Частичная отмена: один слот освобождается, второй остаётся.
    cancelled = await container.booking_service.cancel_bookings(
        user_principal, [confirmed.bookings[0].id], reason="передумал"
    )
    assert len(cancelled) == 1
    remaining = (
        await container.session.execute(
            select(Booking).where(Booking.id == confirmed.bookings[1].id)
        )
    ).scalar_one()
    assert remaining.status == BookingStatus.CONFIRMED
    assert await count_active_bookings(container.session, court.id) == 1


@pytest.mark.asyncio
async def test_promo_is_applied_and_consumed_once(container, user_principal) -> None:
    """Промокод даёт скидку, а лимит расходится ровно на одну бронь."""
    court, business_date = await _prepare(container)
    promo = await seed_promo(container.session)

    hold = await container.booking_service.hold_slots(
        user_principal,
        court_id=court.id,
        business_date=business_date,
        slot_starts=[midday_slot(business_date), midday_slot(business_date, 1)],
        promo_code="padel10",
    )
    assert hold.total_discount == 20
    assert hold.total_price == 180
    await container.booking_service.confirm_group(user_principal, hold.group_id)

    updated = (
        await container.session.execute(select(PromoCode).where(PromoCode.id == promo.id))
    ).scalar_one()
    assert updated.used_count == 1


@pytest.mark.asyncio
async def test_concurrent_holds_do_not_overwrite(container, user_principal) -> None:
    """Два одновременных холда на один слот: успешен только один."""
    court, business_date = await _prepare(container)
    slot = midday_slot(business_date)
    other_user = type(user_principal)(
        user_id=uuid.uuid4(),
        email="other@example.com",
        role=user_principal.role,
        name="Другой Пользователь",
    )

    async def hold(principal):
        async with SessionFactory() as session:
            service = ServiceContainer(session).booking_service
            return await service.hold_slots(
                principal,
                court_id=court.id,
                business_date=business_date,
                slot_starts=[slot],
            )

    results = await asyncio.gather(hold(user_principal), hold(other_user), return_exceptions=True)
    successes = [item for item in results if not isinstance(item, Exception)]
    failures = [item for item in results if isinstance(item, Exception)]

    assert len(successes) == 1, f"Ожидался один успешный холд, получено: {results}"
    assert len(failures) == 1
    assert isinstance(failures[0], ConflictError)
    assert await count_active_bookings(container.session, court.id) == 1


@pytest.mark.asyncio
async def test_expired_hold_frees_slot(container, user_principal) -> None:
    """Просроченный холд освобождает слот и не мешает новой брони."""
    court, business_date = await _prepare(container)
    slot = midday_slot(business_date)
    hold = await container.booking_service.hold_slots(
        user_principal, court_id=court.id, business_date=business_date, slot_starts=[slot]
    )
    # Искусственно «старим» холд, как это сделал бы воркер.
    row = (
        await container.session.execute(select(Booking).where(Booking.group_id == hold.group_id))
    ).scalar_one()
    row.hold_expires_at = now_utc().replace(year=now_utc().year - 1)
    await container.session.commit()

    expired = await container.bookings_repo.expire_holds(now_utc())
    await container.session.commit()
    assert len(expired) == 1
    assert expired[0].status == BookingStatus.EXPIRED

    # Слот снова свободен и доступен другому пользователю.
    new_hold = await container.booking_service.hold_slots(
        user_principal, court_id=court.id, business_date=business_date, slot_starts=[slot]
    )
    assert new_hold.group_id != hold.group_id


@pytest.mark.asyncio
async def test_confirm_after_expiry_rejected(container, user_principal) -> None:
    """Подтвердить просроченный холд нельзя."""
    court, business_date = await _prepare(container)
    hold = await container.booking_service.hold_slots(
        user_principal,
        court_id=court.id,
        business_date=business_date,
        slot_starts=[midday_slot(business_date)],
    )
    row = (
        await container.session.execute(select(Booking).where(Booking.group_id == hold.group_id))
    ).scalar_one()
    row.hold_expires_at = now_utc().replace(year=now_utc().year - 1)
    await container.session.commit()

    with pytest.raises(ConflictError):
        await container.booking_service.confirm_group(user_principal, hold.group_id)


@pytest.mark.asyncio
async def test_closed_day_and_past_date_rejected(container, user_principal) -> None:
    """Закрытый день и неверная дата не дают создать холд."""
    business_date = tomorrow()
    court = await seed_court(container.session)
    await seed_open_day(container.session, business_date, is_open=False, closes=True)
    await seed_price_rule(container.session, business_date, court_id=court.id)

    with pytest.raises(ConflictError):
        await container.booking_service.hold_slots(
            user_principal,
            court_id=court.id,
            business_date=business_date,
            slot_starts=[midday_slot(business_date)],
        )

    # Слот из другого дня не проходит валидацию сетки.
    wrong_slot = generate_slots(business_date)[10][0]
    from app.services.exceptions import ValidationError

    with pytest.raises(ValidationError):
        await container.booking_service.hold_slots(
            user_principal,
            court_id=court.id,
            business_date=business_date - __import__("datetime").timedelta(days=1),
            slot_starts=[wrong_slot],
        )
