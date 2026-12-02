"""Проверка JWT-токенов в основном сервисе.

Gateway уже проверяет токен и права, но основной сервис проверяет подпись
самостоятельно (defence in depth): даже при прямом обращении в обход
gateway поддельный токен не пройдёт. Отзыв токена (logout) контролируется
gateway через Redis-whitelist.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

import jwt

from app.config import settings
from app.models import UserRole
from app.services.exceptions import UnauthorizedError


@dataclass(slots=True)
class UserPrincipal:
    """Аутентифицированный пользователь из JWT."""

    user_id: uuid.UUID
    email: str
    role: UserRole
    name: str | None = None
    telegram_chat_id: str | None = None

    @property
    def is_admin(self) -> bool:
        """Удобный признак администратора."""
        return self.role == UserRole.ADMIN


def decode_access_token(token: str) -> UserPrincipal:
    """Декодирует и валидирует access-токен.

    Проверяются подпись, срок действия, issuer и тип токена. Refresh-токен
    в API не принимается.
    """
    try:
        payload = jwt.decode(
            token,
            settings.jwt_secret,
            algorithms=[settings.jwt_algorithm],
            issuer=settings.jwt_issuer,
            options={"require": ["exp", "sub", "type"]},
        )
    except jwt.ExpiredSignatureError as exc:
        raise UnauthorizedError("Срок действия токена истёк") from exc
    except jwt.PyJWTError as exc:
        raise UnauthorizedError("Некорректный токен") from exc

    if payload.get("type") != "access":
        raise UnauthorizedError("Ожидается access-токен")
    try:
        user_id = uuid.UUID(payload["sub"])
        role = UserRole(payload.get("role", UserRole.USER.value))
    except (ValueError, KeyError) as exc:
        raise UnauthorizedError("Некорректное содержимое токена") from exc

    return UserPrincipal(
        user_id=user_id,
        email=payload.get("email", ""),
        role=role,
        name=payload.get("name"),
        telegram_chat_id=(str(payload["telegram_chat_id"]) if payload.get("telegram_chat_id") else None),
    )
