"""Базовый репозиторий: общая точка доступа к сессии БД.

Репозитории не содержат бизнес-логики — только операции с БД
(требование п. 5 ТЗ). Бизнес-правила живут в сервисном слое.
"""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession


class BaseRepository:
    """Хранит сессию и предоставляет её наследникам."""

    def __init__(self, session: AsyncSession) -> None:
        """Принимает асинхронную сессию SQLAlchemy."""
        self.session = session
