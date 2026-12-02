"""Базовый репозиторий auth-сервиса."""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession


class BaseRepository:
    """Хранит сессию для наследников."""

    def __init__(self, session: AsyncSession) -> None:
        """Принимает асинхронную сессию."""
        self.session = session
