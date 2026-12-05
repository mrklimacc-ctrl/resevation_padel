"""Исключения сервисного слоя.

API-слой переводит их в HTTP-ответы единым обработчиком, а сервисы остаются
независимыми от FastAPI.
"""

from __future__ import annotations


class ServiceError(Exception):
    """Базовая ошибка бизнес-логики с HTTP-совместимым кодом."""

    status_code = 400
    code = "service_error"

    def __init__(self, message: str, *, details: dict | None = None) -> None:
        """Сохраняет сообщение и произвольные детали для клиента."""
        super().__init__(message)
        self.message = message
        self.details = details or {}


class NotFoundError(ServiceError):
    """Запрашиваемый объект не найден."""

    status_code = 404
    code = "not_found"


class ConflictError(ServiceError):
    """Конфликт состояния: слот занят, холд истёк, лимит исчерпан."""

    status_code = 409
    code = "conflict"


class ForbiddenError(ServiceError):
    """Недостаточно прав или объект принадлежит другому пользователю."""

    status_code = 403
    code = "forbidden"


class UnauthorizedError(ServiceError):
    """Нет валидного токена."""

    status_code = 401
    code = "unauthorized"


class ValidationError(ServiceError):
    """Некорректные входные данные, не покрытые Pydantic-схемой."""

    status_code = 422
    code = "validation_error"


class BadRequestError(ServiceError):
    """Некорректный запрос (например, неправильная подпись вебхука)."""

    status_code = 400
    code = "bad_request"


class UpstreamError(ServiceError):
    """Внешний сервис недоступен или вернул ошибку."""

    status_code = 502
    code = "upstream_error"
