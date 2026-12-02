"""Фабрики БД для auth-сервиса (отдельная база от основного сервиса)."""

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
    """Базовый класс ORM-моделей auth-сервиса."""


def create_engine(url: str | None = None, *, echo: bool = False) -> AsyncEngine:
    """Фабрика асинхронного движка."""
    return create_async_engine(
        url or settings.auth_database_url,
        echo=echo,
        pool_pre_ping=True,
        pool_size=5,
        max_overflow=10,
    )


def create_session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    """Фабрика сессий с явными commit/rollback в сервисах."""
    return async_sessionmaker(engine, expire_on_commit=False, autoflush=False)


engine: AsyncEngine = create_engine()
SessionFactory: async_sessionmaker[AsyncSession] = create_session_factory(engine)


async def get_session() -> AsyncIterator[AsyncSession]:
    """FastAPI-зависимость с откатом транзакции при ошибке."""
    async with SessionFactory() as session:
        try:
            yield session
        except Exception:
            await session.rollback()
            raise


async def create_schema(metadata: Any = Base.metadata) -> None:
    """Создаёт схему БД (вместо Alembic на этапе разработки)."""
    async with engine.begin() as connection:
        await connection.run_sync(metadata.create_all)


async def migrate_telegram_chat_id() -> None:
    """Добавляет nullable-колонку с уникальным Telegram chat_id в старую users."""
    async with engine.begin() as connection:
        await connection.execute(
            text("ALTER TABLE users ADD COLUMN IF NOT EXISTS telegram_chat_id VARCHAR(32)")
        )
        await connection.execute(
            text(
                "CREATE UNIQUE INDEX IF NOT EXISTS users_telegram_chat_id_key "
                "ON users (telegram_chat_id) WHERE telegram_chat_id IS NOT NULL"
            )
        )


async def dispose_engine() -> None:
    """Закрывает пул соединений при остановке."""
    await engine.dispose()
