"""Подключение к базе данных и жизненный цикл схемы notification-service."""

from __future__ import annotations

from collections.abc import AsyncIterator

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase

from app.config import settings


class Base(DeclarativeBase):
    """Общая база ORM-моделей notification-service."""


engine = create_async_engine(settings.notification_database_url, pool_pre_ping=True)
SessionFactory = async_sessionmaker(engine, expire_on_commit=False)


async def get_session() -> AsyncIterator[AsyncSession]:
    """Выдаёт сессию БД с откатом незавершённой транзакции при ошибке."""
    async with SessionFactory() as session:
        try:
            yield session
        except Exception:
            await session.rollback()
            raise


async def create_schema() -> None:
    """Создаёт таблицы по ORM-моделям при запуске сервиса."""
    from app import models  # noqa: F401 — регистрирует модели в metadata

    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)


async def dispose_engine() -> None:
    """Закрывает пул соединений при остановке приложения."""
    await engine.dispose()
