"""FastAPI-зависимости: текущий пользователь и проверка прав."""

from __future__ import annotations

from fastapi import Depends, Request

from app.models import UserRole
from app.security.tokens import UserPrincipal, decode_access_token
from app.services.exceptions import ForbiddenError, UnauthorizedError


def _extract_token(request: Request) -> str | None:
    """Достаёт Bearer-токен из заголовка Authorization."""
    header = request.headers.get("Authorization")
    if not header:
        return None
    parts = header.split(maxsplit=1)
    if len(parts) != 2 or parts[0].lower() != "bearer":
        return None
    return parts[1].strip() or None


def get_optional_principal(request: Request) -> UserPrincipal | None:
    """Пользователь, если передан валидный токен; иначе None (публичный доступ)."""
    token = _extract_token(request)
    if not token:
        return None
    try:
        return decode_access_token(token)
    except UnauthorizedError:
        # Для публичных эндпоинтов битый токен не должен ломать просмотр.
        return None


def get_current_principal(request: Request) -> UserPrincipal:
    """Обязательная аутентификация: без валидного токена — 401."""
    token = _extract_token(request)
    if not token:
        raise UnauthorizedError("Требуется авторизация")
    return decode_access_token(token)


def current_admin(
    principal: UserPrincipal = Depends(get_current_principal),
) -> UserPrincipal:
    """FastAPI-зависимость администратора (403 для обычного пользователя)."""
    if principal.role != UserRole.ADMIN:
        raise ForbiddenError("Требуются права администратора")
    return principal
