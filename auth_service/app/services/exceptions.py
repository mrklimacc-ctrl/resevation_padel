"""Исключения auth-сервиса с HTTP-совместимыми кодами."""

from __future__ import annotations


class ServiceError(Exception):
    """Базовая ошибка бизнес-логики."""

    status_code = 400
    code = "service_error"

    def __init__(self, message: str, *, details: dict | None = None) -> None:
        """Сохраняет сообщение и детали."""
        super().__init__(message)
        self.message = message
        self.details = details or {}


class NotFoundError(ServiceError):
    """Объект не найден."""

    status_code = 404
    code = "not_found"


class ConflictError(ServiceError):
    """Конфликт (email занят и т.п.)."""

    status_code = 409
    code = "conflict"


class ForbiddenError(ServiceError):
    """Недостаточно прав."""

    status_code = 403
    code = "forbidden"


class UnauthorizedError(ServiceError):
    """Нет валидной сессии/токена."""

    status_code = 401
    code = "unauthorized"


class ValidationError(ServiceError):
    """Некорректные данные (например, пароль не соответствует политике)."""

    status_code = 422
    code = "validation_error"
