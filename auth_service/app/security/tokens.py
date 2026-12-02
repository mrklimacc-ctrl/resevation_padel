"""Выпуск и проверка JWT (access/refresh)."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

import jwt

from app.config import settings
from app.models import User
from app.services.exceptions import UnauthorizedError


@dataclass(slots=True)
class TokenPair:
    """Пара токенов и их jti (для Redis-whitelist)."""

    access_token: str
    refresh_token: str
    access_jti: str
    refresh_jti: str
    expires_in: int


def _base_claims(user: User, token_type: str, jti: str, ttl: timedelta) -> dict[str, Any]:
    """Формирует общий набор claims для access/refresh."""
    now = datetime.now(timezone.utc)
    return {
        "sub": str(user.id),
        "email": user.email,
        "role": user.role.value,
        "name": f"{user.first_name} {user.last_name}".strip(),
        # ИЗМЕНЕНО: раньше после name формировались type/jti без Telegram ID.
        "telegram_chat_id": user.telegram_chat_id,
        "type": token_type,
        "jti": jti,
        "iss": settings.jwt_issuer,
        "iat": int(now.timestamp()),
        "exp": int((now + ttl).timestamp()),
    }


def create_token_pair(user: User) -> TokenPair:
    """Выпускает access- и refresh-токены для пользователя."""
    access_jti = uuid.uuid4().hex
    refresh_jti = uuid.uuid4().hex
    access_token = jwt.encode(
        _base_claims(user, "access", access_jti, timedelta(seconds=settings.access_ttl_seconds)),
        settings.jwt_secret,
        algorithm=settings.jwt_algorithm,
    )
    refresh_token = jwt.encode(
        _base_claims(user, "refresh", refresh_jti, timedelta(seconds=settings.refresh_ttl_seconds)),
        settings.jwt_secret,
        algorithm=settings.jwt_algorithm,
    )
    return TokenPair(
        access_token=access_token,
        refresh_token=refresh_token,
        access_jti=access_jti,
        refresh_jti=refresh_jti,
        expires_in=settings.access_ttl_seconds,
    )


def decode_token(token: str, expected_type: str) -> dict[str, Any]:
    """Декодирует токен и проверяет подпись, issuer, срок и тип."""
    try:
        payload = jwt.decode(
            token,
            settings.jwt_secret,
            algorithms=[settings.jwt_algorithm],
            issuer=settings.jwt_issuer,
            options={"require": ["exp", "sub", "type", "jti"]},
        )
    except jwt.ExpiredSignatureError as exc:
        raise UnauthorizedError("Срок действия токена истёк") from exc
    except jwt.PyJWTError as exc:
        raise UnauthorizedError("Некорректный токен") from exc
    if payload.get("type") != expected_type:
        raise UnauthorizedError(f"Ожидается токен типа {expected_type}")
    return payload


def user_id_from_claims(claims: dict[str, Any]) -> uuid.UUID:
    """Извлекает UUID пользователя из claims."""
    try:
        return uuid.UUID(str(claims["sub"]))
    except (KeyError, ValueError) as exc:
        raise UnauthorizedError("Некорректный идентификатор пользователя в токене") from exc
