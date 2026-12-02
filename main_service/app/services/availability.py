"""Карта доступности слотов: свободно/занято/закрыто/прошло + цены."""

from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta

from app.config import settings
from app.models import Booking, BookingStatus, UserRole
from app.repositories.bookings import BookingsRepository
from app.repositories.courts import CourtsRepository
from app.repositories.day_openings import DayOpeningsRepository
from app.services.dto import DayAvailability, PriceInfo, SlotView
from app.services.exceptions import NotFoundError
from app.services.pricing import PriceResolver, PricingService
from app.utils.datetime_utils import club_today, generate_slots, now_utc


class AvailabilityService:
    """Собирает интерактивную карту дня для корта."""

    def __init__(
        self,
        courts_repo: CourtsRepository,
        bookings_repo: BookingsRepository,
        openings_repo: DayOpeningsRepository,
        pricing_service: PricingService,
    ) -> None:
        """Принимает репозитории и сервис цен."""
        self.courts_repo = courts_repo
        self.bookings_repo = bookings_repo
        self.openings_repo = openings_repo
        self.pricing_service = pricing_service

    async def get_day(
        self,
        court_id: uuid.UUID,
        business_date: date,
        *,
        viewer_id: uuid.UUID | None = None,
        viewer_role: UserRole | None = None,
    ) -> DayAvailability:
        """Возвращает слоты корта на рабочий день.

        Смотреть может любой (в т.ч. неавторизованный); id чужих броней
        не раскрываются, отмечается только ``is_mine`` для владельца.
        """
        court = await self.courts_repo.get(court_id)
        if court is None:
            raise NotFoundError("Корт не найден")
        if not court.is_active and viewer_role != UserRole.ADMIN:
            raise NotFoundError("Корт не найден")

        now = now_utc()
        today = club_today()
        opening = await self.openings_repo.get_by_date(business_date)

        # Классификация дня для UI.
        if business_date < today:
            day_status = "past"
        elif business_date > today + timedelta(days=settings.booking_horizon_days):
            day_status = "out_of_horizon"
        elif opening is None:
            day_status = "no_plan"
        elif opening.is_open and opening.opens_at <= now:
            day_status = "open"
        elif opening.closed_at is not None:
            day_status = "closed"
        else:
            day_status = "scheduled"

        resolver: PriceResolver = await self.pricing_service.build_resolver(court_id)
        bookings = await self.bookings_repo.list_active_by_court_date(court_id, business_date)
        by_start: dict[datetime, Booking] = {b.slot_start: b for b in bookings}

        is_admin = viewer_role == UserRole.ADMIN
        slots: list[SlotView] = []
        for slot_start, slot_end in generate_slots(business_date):
            price_info: PriceInfo = resolver.resolve(slot_start, business_date)
            booking = by_start.get(slot_start)

            if booking is not None:
                status = {
                    BookingStatus.HELD: "held",
                    BookingStatus.CONFIRMED: "booked",
                    BookingStatus.BLOCKED: "blocked",
                }.get(booking.status, "booked")
            elif day_status == "open" and slot_end <= now:
                status = "past"
            elif day_status == "open":
                status = "free"
            else:
                # День ещё не открыт/закрыт/в прошлом — слоты недоступны.
                status = "closed" if slot_end > now else "past"

            is_mine = bool(booking and viewer_id and booking.user_id == viewer_id)
            is_bookable = (
                status == "free"
                and day_status == "open"
                and slot_start > now
            )
            reveal_id = is_admin or is_mine
            slots.append(
                SlotView(
                    slot_start=slot_start,
                    slot_end=slot_end,
                    status=status,
                    price=price_info.price,
                    currency=price_info.currency,
                    is_bookable=is_bookable,
                    is_mine=is_mine,
                    booking_id=booking.id if (booking and reveal_id) else None,
                    group_id=booking.group_id if (booking and reveal_id) else None,
                )
            )

        return DayAvailability(
            court_id=court.id,
            court_name=court.name,
            business_date=business_date,
            day_status=day_status,
            is_open=day_status == "open",
            opens_at=opening.opens_at if opening else None,
            slots=slots,
        )

    async def get_all_courts(
        self,
        business_date: date,
        *,
        viewer_id: uuid.UUID | None = None,
        viewer_role: UserRole | None = None,
    ) -> list[DayAvailability]:
        """Карта доступности сразу по всем активным кортам (главная страница)."""
        courts = await self.courts_repo.list(active_only=True)
        result: list[DayAvailability] = []
        for court in courts:
            result.append(
                await self.get_day(
                    court.id,
                    business_date,
                    viewer_id=viewer_id,
                    viewer_role=viewer_role,
                )
            )
        return result
