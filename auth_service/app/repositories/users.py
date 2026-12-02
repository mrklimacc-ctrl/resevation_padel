"""Репозиторий пользователей auth-сервиса."""

from __future__ import annotations

import uuid

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import User
from app.repositories.base import BaseRepository


class UsersRepository(BaseRepository):
    """Операции с таблицей ``users``."""

    def __init__(self, session: AsyncSession) -> None:
        """Инициализирует репозиторий."""
        super().__init__(session)

    async def get(self, user_id: uuid.UUID, *, for_update: bool = False) -> User | None:
        """Пользователь по id."""
        stmt = select(User).where(User.id == user_id)
        if for_update:
            stmt = stmt.with_for_update()
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_by_email(self, email: str) -> User | None:
        """Пользователь по email (email уже нормализован в нижний регистр)."""
        result = await self.session.execute(select(User).where(User.email == email))
        return result.scalar_one_or_none()

    async def create(self, user: User) -> User:
        """Создаёт пользователя."""
        self.session.add(user)
        await self.session.flush()
        return user

    async def list(
        self,
        *,
        query: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> tuple[list[User], int]:
        """Постраничный список пользователей с поиском по email/имени."""
        conditions = []
        if query:
            pattern = f"%{query.strip().lower()}%"
            conditions.append(
                or_(
                    func.lower(User.email).like(pattern),
                    func.lower(User.first_name).like(pattern),
                    func.lower(User.last_name).like(pattern),
                )
            )
        count_stmt = select(func.count()).select_from(User).where(*conditions)
        total = int((await self.session.execute(count_stmt)).scalar_one())
        stmt = (
            select(User)
            .where(*conditions)
            .order_by(User.created_at.desc())
            .limit(limit)
            .offset(offset)
        )
        result = await self.session.execute(stmt)
        return list(result.scalars().all()), total
