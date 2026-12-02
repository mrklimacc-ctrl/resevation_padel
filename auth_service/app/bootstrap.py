"""Создание первого администратора при старте auth-сервиса."""

from __future__ import annotations

import logging

from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.models import User, UserRole
from app.repositories.users import UsersRepository
from app.security.passwords import hash_password, validate_password

logger = logging.getLogger(__name__)


async def bootstrap_admin(session: AsyncSession) -> None:
    """Создаёт админа из .env, если он ещё не существует.

    Пароль проверяется политикой; при некорректном значении сервис падает
    на старте — лучше явная ошибка конфигурации, чем «тихо без админа».
    """
    if not settings.bootstrap_admin_email or not settings.bootstrap_admin_password:
        logger.info("BOOTSTRAP_ADMIN_* не заданы — администратор не создаётся")
        return

    email = settings.bootstrap_admin_email.strip().lower()
    repo = UsersRepository(session)
    existing = await repo.get_by_email(email)
    if existing is not None:
        logger.info("Администратор %s уже существует", email)
        return

    validate_password(settings.bootstrap_admin_password)
    admin = User(
        email=email,
        first_name=settings.bootstrap_admin_first_name,
        last_name=settings.bootstrap_admin_last_name,
        password_hash=hash_password(settings.bootstrap_admin_password),
        role=UserRole.ADMIN,
        is_active=True,
    )
    session.add(admin)
    await session.commit()
    logger.info("Создан администратор %s (%s)", email, admin.id)
