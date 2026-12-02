"""Фабрики подключения к БД и жизненный цикл SQLAlchemy.

Здесь же лежит декларативная база ``Base`` и зависимость ``get_session``
для FastAPI. Конкретные таблицы описаны в ``models.py`` (требование п. 8 ТЗ).
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy import text
from sqlalchemy.orm import DeclarativeBase

from app.config import settings


class Base(DeclarativeBase):
    """Базовый класс всех ORM-моделей основного сервиса."""


def create_engine(url: str | None = None, *, echo: bool = False) -> AsyncEngine:
    """Фабрика асинхронного движка SQLAlchemy.

    ``pool_pre_ping`` защищает от «протухших» соединений после рестарта БД,
    ``pool_size``/``max_overflow`` рассчитаны на небольшую нагрузку (~100
    пользователей в день), но с запасом для Celery-воркеров.
    """
    return create_async_engine(
        url or settings.main_database_url,
        echo=echo,
        pool_pre_ping=True,
        pool_size=10,
        max_overflow=20,
    )


def create_session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    """Фабрика сессий: commit/rollback выполняет сервисный слой явно."""
    return async_sessionmaker(engine, expire_on_commit=False, autoflush=False)


# Модульные движок и фабрика сессий: используются и API, и Celery-задачами.
engine: AsyncEngine = create_engine()
SessionFactory: async_sessionmaker[AsyncSession] = create_session_factory(engine)


async def get_session() -> AsyncIterator[AsyncSession]:
    """FastAPI-зависимость: выдаёт сессию и гарантированно закрывает её."""
    async with SessionFactory() as session:
        yield session


async def create_schema(metadata: Any = Base.metadata) -> None:
    """Создаёт схему БД по моделям (вместо Alembic на этапе разработки).

    Осознанное решение из ТЗ (п. 7): миграции пока не нужны, данных нет.
    В продакшене этот вызов следует заменить на Alembic.
    """
    async with engine.begin() as connection:
        await connection.run_sync(metadata.create_all)
        # ИЗМЕНЕНО: create_all не добавляет новые колонки существующим таблицам.
        # Старая схема bookings не содержала telegram chat id.
        await connection.execute(
            text("ALTER TABLE bookings ADD COLUMN IF NOT EXISTS user_telegram_chat_id VARCHAR(32)")
        )
        # ИЗМЕНЕНО: поля репутации для no_show/no_pay. create_all не меняет
        # уже существующую таблицу bookings, поэтому добавляем идемпотентно.
        await connection.execute(
            text("ALTER TABLE bookings ADD COLUMN IF NOT EXISTS penalty_points SMALLINT NOT NULL DEFAULT 0")
        )
        await connection.execute(
            text("ALTER TABLE bookings ADD COLUMN IF NOT EXISTS penalty_resolved BOOLEAN NOT NULL DEFAULT false")
        )
        await connection.execute(
            text("ALTER TABLE bookings ADD COLUMN IF NOT EXISTS penalty_resolved_at TIMESTAMPTZ")
        )
        await connection.execute(
            text("ALTER TABLE bookings ADD COLUMN IF NOT EXISTS penalty_resolved_by_id UUID")
        )
        await connection.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_bookings_user_penalties "
                "ON bookings (user_id, penalty_resolved) WHERE penalty_points > 0"
            )
        )


async def dispose_engine() -> None:
    """Корректно закрывает пул соединений при остановке приложения."""
    await engine.dispose()
