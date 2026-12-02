"""Зависимости auth-сервиса: текущая сессия, админ, сборка сервиса."""

from __future__ import annotations

from dataclasses import dataclass

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_session
from app.models import User, UserRole
from app.repositories.auth_events import AuthEventsRepository
from app.repositories.users import UsersRepository
from app.security.redis_client import get_redis
from app.security.sessions import SessionStore
from app.security.tokens import decode_token, user_id_from_claims
from app.services.auth import AuthService
from app.services.exceptions import ForbiddenError, UnauthorizedError


@dataclass(slots=True)
class CurrentSession:
    """Аутентифицированная сессия: пользователь и jti access-токена."""

    user: User
    access_jti: str


def extract_bearer_token(request: Request) -> str | None:
    """Достаёт Bearer-токен из заголовка Authorization."""
    header = request.headers.get("Authorization")
    if not header:
        return None
    parts = header.split(maxsplit=1)
    if len(parts) != 2 or parts[0].lower() != "bearer":
        return None
    return parts[1].strip() or None


def get_session_store() -> SessionStore:
    """Redis-хранилище сессий (синглтон клиента)."""
    return SessionStore(get_redis())


def get_auth_service(session: AsyncSession = Depends(get_session)) -> AuthService:
    """Собирает AuthService на текущий запрос."""
    return AuthService(
        session,
        UsersRepository(session),
        AuthEventsRepository(session),
        SessionStore(get_redis()),
    )


async def get_current_session(
    request: Request,
    session: AsyncSession = Depends(get_session),
) -> CurrentSession:
    """Проверяет access-токен, Redis-whitelist и активность пользователя."""
    token = extract_bearer_token(request)
    if not token:
        raise UnauthorizedError("Требуется авторизация")
    claims = decode_token(token, "access")
    user_id = user_id_from_claims(claims)
    jti = str(claims["jti"])

    store = SessionStore(get_redis())
    if not await store.is_access_active(jti):
        raise UnauthorizedError("Сессия завершена — войдите заново")

    user = await UsersRepository(session).get(user_id)
    if user is None or not user.is_active:
        raise UnauthorizedError("Пользователь не найден или заблокирован")
    return CurrentSession(user=user, access_jti=jti)


async def get_current_user(
    current: CurrentSession = Depends(get_current_session),
) -> User:
    """Текущий пользователь (без jti)."""
    return current.user


async def current_admin(
    current: CurrentSession = Depends(get_current_session),
) -> User:
    """Текущий администратор (403 для обычного пользователя)."""
    if current.user.role != UserRole.ADMIN:
        raise ForbiddenError("Требуются права администратора")
    return current.user


def client_info(request: Request) -> tuple[str | None, str | None]:
    """Возвращает IP и User-Agent клиента (для истории авторизаций)."""
    ip = request.client.host if request.client else None
    return ip, request.headers.get("User-Agent")
