"""Auth-outbox: доставка уведомлений о регистрации через notification-service.

Событие пишется в БД auth-сервиса в той же транзакции, что и создание
пользователя. Фоновый dispatcher повторяет отправку до успеха, поэтому
падение notification-service не теряет уведомление.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
from datetime import datetime, timezone
from typing import Any

import httpx

from app.config import settings
from app.database import SessionFactory
from app.models import User
from app.repositories.outbox import NotificationOutboxRepository

logger = logging.getLogger(__name__)

EVENT_TYPE = "user_registered"


def _sign(body: bytes) -> str:
    """Подписывает service-to-service запрос HMAC-SHA256."""
    return hmac.new(
        settings.service_webhook_secret.encode("utf-8"), body, hashlib.sha256
    ).hexdigest()


def _payload(user: User, registered_at: datetime) -> dict[str, Any]:
    """Собирает безопасный снапшот пользователя для уведомления."""
    return {
        "user": {
            "id": str(user.id),
            "email": user.email,
            "name": f"{user.first_name} {user.last_name}".strip(),
            "telegram_username": user.telegram_username,
            "telegram_chat_id": user.telegram_chat_id,
        },
        "registered_at": registered_at.isoformat(),
    }


async def enqueue_registration(
    session,
    user: User,
    *,
    registered_at: datetime | None = None,
) -> None:
    """Добавляет событие регистрации в текущую транзакцию."""
    if not settings.registration_outbox_enabled:
        return
    moment = registered_at or datetime.now(timezone.utc)
    repo = NotificationOutboxRepository(session)
    await repo.add(
        event_type=EVENT_TYPE,
        aggregate_id=str(user.id),
        payload=_payload(user, moment),
    )


class RegistrationOutboxDispatcher:
    """Отправляет auth-события в notification-service с повторами."""

    async def dispatch_batch(self, *, limit: int = 50) -> dict[str, int]:
        """Забирает пачку событий и фиксирует результат по каждому."""
        stats = {"sent": 0, "failed": 0}
        async with SessionFactory() as session:
            repo = NotificationOutboxRepository(session)
            events = await repo.fetch_pending(limit=limit)
            if not events:
                await session.rollback()
                return stats
            snapshots = [
                (event.id, event.event_type, event.payload, event.attempts) for event in events
            ]
            # Коммит освобождает FOR UPDATE SKIP LOCKED до сетевых вызовов.
            await session.commit()

        endpoint = f"{settings.notification_service_url.rstrip('/')}/notifications/v1/dispatch"
        async with httpx.AsyncClient(timeout=httpx.Timeout(15.0, connect=5.0)) as client:
            for event_id, event_type, payload, attempts in snapshots:
                body = json.dumps(
                    {
                        "event_id": str(event_id),
                        "event_type": event_type,
                        "payload": payload,
                        "attempt": attempts + 1,
                    },
                    ensure_ascii=False,
                    separators=(",", ":"),
                ).encode("utf-8")
                now = datetime.now(timezone.utc)
                try:
                    response = await client.post(
                        endpoint,
                        content=body,
                        headers={
                            "Content-Type": "application/json",
                            "X-Signature": _sign(body),
                        },
                    )
                    response.raise_for_status()
                except Exception as exc:  # noqa: BLE001 — повторяем любую ошибку доставки
                    error = f"{type(exc).__name__}: {exc}"
                    async with SessionFactory() as session:
                        repo = NotificationOutboxRepository(session)
                        await repo.mark_failed(
                            event_id,
                            error=error,
                            now=now,
                            attempts=attempts + 1,
                        )
                        await session.commit()
                    stats["failed"] += 1
                    logger.warning("Auth-outbox: событие %s не доставлено: %s", event_id, error)
                else:
                    async with SessionFactory() as session:
                        repo = NotificationOutboxRepository(session)
                        await repo.mark_sent(event_id, now=now)
                        await session.commit()
                    stats["sent"] += 1
        return stats


async def run_registration_outbox(stop_event: asyncio.Event) -> None:
    """Фоновая задача: отправляет накопленные auth-события до остановки."""
    dispatcher = RegistrationOutboxDispatcher()
    while not stop_event.is_set():
        try:
            await dispatcher.dispatch_batch()
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 — не останавливаем сервис из-за сбоя доставки
            logger.exception("Сбой auth-outbox dispatcher")
        try:
            await asyncio.wait_for(
                stop_event.wait(),
                timeout=settings.outbox_dispatch_interval_seconds,
            )
        except asyncio.TimeoutError:
            continue
