"""Прокси админского архива уведомлений к notification-service.

Основной сервис не хранит копии уведомлений: они лежат в отдельной
notification-БД. Здесь выполняется только авторизованный вызов admin API
с внутренним X-Admin-Key.
"""

from __future__ import annotations

import logging
import uuid
from typing import Any

import httpx

from app.config import settings
from app.schemas.notifications import (
    NotificationCopyListOut,
    NotificationCopyOut,
)
from app.security.tokens import UserPrincipal
from app.services.exceptions import NotFoundError, UpstreamError

logger = logging.getLogger(__name__)

_MAX_UPSTREAM_ERROR = 1000


class NotificationAdminService:
    """Читает архив копий через notification-service."""

    def __init__(
        self,
        *,
        base_url: str | None = None,
        admin_key: str | None = None,
        timeout: float = 10.0,
    ) -> None:
        """Принимает адрес notification-service и внутренний ключ."""
        self.base_url = (base_url or settings.notification_service_url).rstrip("/")
        self.admin_key = admin_key or settings.service_webhook_secret
        self.timeout = timeout

    async def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Выполняет запрос к notification admin API и разбирает ошибки."""
        url = f"{self.base_url}{path}"
        headers = {"X-Admin-Key": self.admin_key}
        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                response = await client.request(
                    method, url, params=params, json=json, headers=headers
                )
        except (httpx.RequestError, TimeoutError, OSError) as exc:
            logger.error("notification-service недоступен: %s %s: %s", method, url, exc)
            raise UpstreamError(
                "Сервис уведомлений недоступен", details={"reason": str(exc)[:300]}
            ) from exc

        if response.status_code == 404:
            raise NotFoundError("Копия уведомления не найдена")
        if response.status_code >= 400:
            logger.error(
                "notification-service вернул ошибку %s: %s",
                response.status_code,
                response.text[:_MAX_UPSTREAM_ERROR],
            )
            raise UpstreamError(
                "Сервис уведомлений вернул ошибку",
                details={"status": response.status_code},
            )
        try:
            data = response.json()
        except ValueError as exc:
            logger.error("notification-service вернул некорректный JSON")
            raise UpstreamError("Некорректный ответ сервиса уведомлений") from exc
        if not isinstance(data, dict):
            raise UpstreamError("Некорректный формат ответа сервиса уведомлений")
        return data

    async def list_copies(
        self,
        principal: UserPrincipal,
        *,
        limit: int,
        offset: int,
        is_read: bool | None = None,
        event_type: str | None = None,
        kind: str | None = None,
    ) -> NotificationCopyListOut:
        """Возвращает страницу архива копий."""
        logger.info(
            "Админ %s запрашивает копии уведомлений limit=%s offset=%s",
            principal.user_id,
            limit,
            offset,
        )
        params: dict[str, Any] = {"limit": limit, "offset": offset}
        if is_read is not None:
            params["is_read"] = str(is_read).lower()
        if event_type:
            params["event_type"] = event_type
        if kind:
            params["kind"] = kind
        data = await self._request(
            "GET", "/notifications/v1/admin/copies", params=params
        )
        return NotificationCopyListOut.model_validate(data)

    async def get_copy(
        self, principal: UserPrincipal, copy_id: uuid.UUID
    ) -> NotificationCopyOut:
        """Возвращает одну копию по id."""
        logger.info("Админ %s открывает копию %s", principal.user_id, copy_id)
        data = await self._request(
            "GET", f"/notifications/v1/admin/copies/{copy_id}"
        )
        return NotificationCopyOut.model_validate(data)

    async def set_read(
        self, principal: UserPrincipal, copy_id: uuid.UUID, is_read: bool
    ) -> NotificationCopyOut:
        """Меняет признак прочтения копии."""
        logger.info(
            "Админ %s меняет прочтение копии %s на %s",
            principal.user_id,
            copy_id,
            is_read,
        )
        data = await self._request(
            "PATCH",
            f"/notifications/v1/admin/copies/{copy_id}",
            json={"is_read": is_read},
        )
        return NotificationCopyOut.model_validate(data)
