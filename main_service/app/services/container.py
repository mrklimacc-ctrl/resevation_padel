"""Контейнер сервисов: собирает зависимости на один HTTP-запрос.

Все сервисы используют одну и ту же сессию БД, поэтому бизнес-операция
выполняется в одной транзакции. Это упрощает API-слой: эндпоинт вызывает
ровно один метод сервиса.
"""

from __future__ import annotations

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_session
from app.repositories.audit import AuditRepository
from app.repositories.bookings import BookingsRepository
from app.repositories.courts import CourtsRepository
from app.repositories.day_openings import DayOpeningsRepository
from app.repositories.outbox import NotificationOutboxRepository
from app.repositories.payments import PaymentTransactionsRepository
from app.repositories.price_rules import PriceRulesRepository
from app.repositories.promo_codes import PromoCodesRepository
from app.services.admin import AdminService
from app.services.availability import AvailabilityService
from app.services.bookings import BookingService
from app.services.day_openings import DayOpeningService
from app.services.notification_admin import NotificationAdminService
from app.services.notifications import (
    NotificationCallbackService,
    NotificationDispatcherService,
)
from app.services.payments import PaymentService
from app.services.pricing import PricingService
from app.services.promo import PromoService


class ServiceContainer:
    """Лениво создаёт репозитории и сервисы для одной сессии."""

    def __init__(self, session: AsyncSession) -> None:
        """Создаёт все зависимости от переданной сессии."""
        self.session = session
        self.courts_repo = CourtsRepository(session)
        self.price_rules_repo = PriceRulesRepository(session)
        self.promo_codes_repo = PromoCodesRepository(session)
        self.bookings_repo = BookingsRepository(session)
        self.openings_repo = DayOpeningsRepository(session)
        self.outbox_repo = NotificationOutboxRepository(session)
        self.payments_repo = PaymentTransactionsRepository(session)
        self.audit_repo = AuditRepository(session)

        self.pricing_service = PricingService(self.price_rules_repo)
        self.promo_service = PromoService(self.promo_codes_repo)
        self.day_service = DayOpeningService(session, self.openings_repo)

        self.booking_service = BookingService(
            session,
            self.courts_repo,
            self.bookings_repo,
            self.openings_repo,
            self.promo_codes_repo,
            self.outbox_repo,
            self.pricing_service,
            self.promo_service,
        )
        self.availability_service = AvailabilityService(
            self.courts_repo,
            self.bookings_repo,
            self.openings_repo,
            self.pricing_service,
        )
        self.admin_service = AdminService(
            session,
            self.courts_repo,
            self.price_rules_repo,
            self.promo_codes_repo,
            self.bookings_repo,
            self.openings_repo,
            self.audit_repo,
            self.pricing_service,
            self.promo_service,
            self.day_service,
        )
        self.payment_service = PaymentService(
            session,
            self.bookings_repo,
            self.payments_repo,
        )
        self.notification_dispatcher = NotificationDispatcherService(session, self.outbox_repo)
        self.notification_callback = NotificationCallbackService(session, self.outbox_repo)
        # Архив копий живёт в notification-БД, поэтому сервис только проксирует
        # запросы и не использует основную сессию.
        self.notification_admin_service = NotificationAdminService()


def get_container(session: AsyncSession = Depends(get_session)) -> ServiceContainer:
    """FastAPI-зависимость: контейнер сервисов на текущий запрос."""
    return ServiceContainer(session)
