"""Проверка JWT и Redis-whitelist в gateway."""

from __future__ import annotations

from dataclasses import dataclass

import jwt

from app.config import settings


@dataclass(slots=True)
class UserContext:
    """Данные пользователя, извлечённые из проверенного токена."""

    user_id: str
    email: str
    role: str
    name: str
    jti: str

    @property
    def is_admin(self) -> bool:
        """Признак администратора."""
        return self.role == "admin"


class TokenError(Exception):
    """Токен отсутствует, просрочен или недействителен."""


def decode_access_token(token: str) -> UserContext:
    """Проверяет подпись/срок/issuer и возвращает контекст пользователя."""
    try:
        payload = jwt.decode(
            token,
            settings.jwt_secret,
            algorithms=[settings.jwt_algorithm],
            issuer=settings.jwt_issuer,
            options={"require": ["exp", "sub", "type", "jti"]},
        )
    except jwt.ExpiredSignatureError as exc:
        raise TokenError("Срок действия токена истёк") from exc
    except jwt.PyJWTError as exc:
        raise TokenError("Некорректный токен") from exc

    if payload.get("type") != "access":
        raise TokenError("Ожидается access-токен")
    return UserContext(
        user_id=str(payload["sub"]),
        email=payload.get("email", ""),
        role=payload.get("role", "user"),
        name=payload.get("name", ""),
        jti=str(payload["jti"]),
    )
