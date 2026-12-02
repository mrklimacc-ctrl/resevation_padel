"""Общие фикстуры тестов основного сервиса.

Тесты работают с настоящим PostgreSQL (частичный уникальный индекс и
поведение транзакций нельзя достоверно проверить на SQLite). В Docker
используется отдельная БД ``padel_test``.
"""

from __future__ import annotations

import os
from datetime import date, datetime, time, timedelta
from decimal import Decimal

# Переключаем приложение на тестовую БД ДО импорта app.config.
_TEST_URL = os.environ.get(
    "TEST_DATABASE_URL",
    "postgresql+asyncpg://padel:padel_dev_password@localhost:5432/padel_test",
)
os.environ["MAIN_DATABASE_URL"] = _TEST_URL
os.environ.setdefault("BOOTSTRAP_DEMO_DATA", "false")

import pytest  # noqa: E402
from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import AsyncSession  # noqa: E402

from app.database import Base, SessionFactory, engine  # noqa: E402
from app.models import (  # noqa: E402
    Booking,
    BookingDayOpening,
    Court,
    PriceRule,
    PromoCode,
    UserRole,
)
from app.security.tokens import UserPrincipal  # noqa: E402
from app.services.container import ServiceContainer  # noqa: E402
from app.utils.datetime_utils import club_today, generate_slots, now_utc  # noqa: E402


@pytest.fixture(scope="session", autouse=True)
async def _schema():
    """Создаёт схему один раз на сессию и удаляет в конце."""
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.drop_all)
        await connection.run_sync(Base.metadata.create_all)
    yield
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.drop_all)
    await engine.dispose()


@pytest.fixture(autouse=True)
async def _clean_db(_schema):
    """Очищает таблицы перед каждым тестом, чтобы тесты были независимы."""
    tables = ", ".join(f'"{table.name}"' for table in Base.metadata.sorted_tables)
    async with engine.begin() as connection:
        await connection.execute(text(f"TRUNCATE {tables} RESTART IDENTITY CASCADE"))
    yield


@pytest.fixture
async def session() -> AsyncSession:
    """Сессия БД на текущий тест."""
    async with SessionFactory() as db_session:
        yield db_session


@pytest.fixture
def container(session: AsyncSession) -> ServiceContainer:
    """Контейнер сервисов на тестовой сессии."""
    return ServiceContainer(session)


@pytest.fixture
def user_principal() -> UserPrincipal:
    """Обычный пользователь для запросов бронирования."""
    return UserPrincipal(
        user_id=__import__("uuid").uuid4(),
        email="user@example.com",
        role=UserRole.USER,
        name="Тестовый Пользователь",
    )


@pytest.fixture
def admin_principal() -> UserPrincipal:
    """Администратор для админских операций."""
    return UserPrincipal(
        user_id=__import__("uuid").uuid4(),
        email="admin@example.com",
        role=UserRole.ADMIN,
        name="Админ Клуба",
    )


def tomorrow() -> date:
    """Завтрашняя дата по времени клуба (всегда доступна для брони)."""
    return club_today() + timedelta(days=1)


def midday_slot(business_date: date, offset: int = 0) -> datetime:
    """Возвращает слот около полудня (безопасно вдали от полуночи)."""
    # Индекс 8 = 12:00 при старте в 08:00 и шаге 30 минут.
    return generate_slots(business_date)[8 + offset][0]


async def seed_court(session: AsyncSession, name: str = "Корт А") -> Court:
    """Создаёт активный корт."""
    court = Court(name=name, description="Тестовый корт", is_active=True, sort_order=1)
    session.add(court)
    await session.commit()
    return court


async def seed_open_day(
    session: AsyncSession,
    business_date: date,
    *,
    is_open: bool = True,
    closes: bool = False,
) -> BookingDayOpening:
    """Создаёт план открытия дня (по умолчанию открыт и доступен)."""
    now = now_utc()
    opening = BookingDayOpening(
        business_date=business_date,
        opens_at=now - timedelta(minutes=1),
        is_open=is_open,
        opened_at=now - timedelta(minutes=1) if is_open else None,
        closed_at=now if closes else None,
    )
    session.add(opening)
    await session.commit()
    return opening


async def seed_price_rule(
    session: AsyncSession,
    business_date: date,
    *,
    court_id=None,
    price: str = "100",
) -> PriceRule:
    """Создаёт тариф на весь день для дня недели указанной даты."""
    rule = PriceRule(
        court_id=court_id,
        weekday=business_date.weekday(),
        start_time=time(0, 0),
        end_time=time(23, 59),
        price=Decimal(price),
        currency="GEL",
        is_active=True,
    )
    session.add(rule)
    await session.commit()
    return rule


async def seed_promo(session: AsyncSession, *, code: str = "PADEL10") -> PromoCode:
    """Создаёт простой процентный промокод."""
    promo = PromoCode(
        code=code,
        description="Тестовая скидка",
        discount_type="percent",
        discount_value=Decimal("10"),
        max_uses=100,
        is_active=True,
    )
    session.add(promo)
    await session.commit()
    return promo


async def count_active_bookings(session: AsyncSession, court_id) -> int:
    """Считает активные строки броней корта (для проверки гонок)."""
    from sqlalchemy import func, select

    stmt = select(func.count()).select_from(Booking).where(
        Booking.court_id == court_id,
        Booking.status.in_(["held", "confirmed", "blocked"]),
    )
    return int((await session.execute(stmt)).scalar_one())
