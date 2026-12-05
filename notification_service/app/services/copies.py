"""Сервис архива копий уведомлений.

Копии не отправляются администратору во внешние каналы: они складываются
в отдельную таблицу notification-БД и читаются через admin API.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from app.database import SessionFactory
from app.models import NotificationCopy, NotificationDelivery
from app.repositories.copies import NotificationCopiesRepository
from app.templates import NotificationContent


def _recipient_summary(recipients: list[dict[str, Any]]) -> list[dict[str, str]]:
    """Оставляет в копии только канал и адрес без тел сообщений."""
    return [
        {
            "channel": str(item.get("channel") or ""),
            "recipient": str(item.get("recipient") or ""),
        }
        for item in recipients
    ]


class NotificationCopyService:
    """Сохраняет копии и отдаёт их администратору."""

    async def store_event_copy(
        self,
        event: dict[str, Any],
        content: NotificationContent,
        recipients: list[dict[str, Any]],
    ) -> None:
        """Архивирует отрендеренное пользовательское уведомление."""
        async with SessionFactory() as session:
            repository = NotificationCopiesRepository(session)
            await repository.create(
                event_id=str(event["event_id"]),
                event_type=str(event["event_type"]),
                kind="event",
                subject=content.subject,
                text_body=content.text,
                html_body=content.html,
                payload=event.get("payload"),
                recipients=_recipient_summary(recipients),
            )

    async def store_delivery_error(
        self, event: dict[str, Any], error_rows: list[NotificationDelivery]
    ) -> None:
        """Архивирует служебную ошибку доставки вместо отправки админу."""
        detail_lines = [
            f"{row.channel} → {row.recipient}: {row.last_error or 'повторная отправка не удалась'}"
            for row in error_rows
        ]
        body = (
            f"Ошибка доставки уведомления {event['event_id']} ({event['event_type']}).\n"
            + "\n".join(detail_lines)
            + "\nСобытие доступно в панели уведомлений."
        )[:4000]
        async with SessionFactory() as session:
            repository = NotificationCopiesRepository(session)
            await repository.create(
                event_id=str(event["event_id"]),
                event_type=str(event["event_type"]),
                kind="delivery_error",
                subject="Ошибка доставки уведомления",
                text_body=body,
                html_body=None,
                payload=event.get("payload"),
                recipients=None,
            )

    async def list_copies(
        self,
        *,
        limit: int,
        offset: int,
        is_read: bool | None = None,
        event_type: str | None = None,
        kind: str | None = None,
    ) -> tuple[list[NotificationCopy], int, int]:
        """Возвращает страницу архива и счётчики."""
        async with SessionFactory() as session:
            repository = NotificationCopiesRepository(session)
            return await repository.list(
                limit=limit,
                offset=offset,
                is_read=is_read,
                event_type=event_type,
                kind=kind,
            )

    async def get_copy(self, copy_id: uuid.UUID) -> NotificationCopy:
        """Возвращает копию или поднимает LookupError для API-слоя."""
        async with SessionFactory() as session:
            repository = NotificationCopiesRepository(session)
            row = await repository.get(copy_id)
            if row is None:
                raise LookupError("Копия уведомления не найдена")
            return row

    async def set_read(self, copy_id: uuid.UUID, is_read: bool) -> NotificationCopy:
        """Отмечает копию прочитанной или возвращает её в непрочитанные."""
        async with SessionFactory() as session:
            repository = NotificationCopiesRepository(session)
            row = await repository.set_read(
                copy_id, is_read, datetime.now(timezone.utc)
            )
            if row is None:
                raise LookupError("Копия уведомления не найдена")
            return row
