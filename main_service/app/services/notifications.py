"""Доставка уведомлений через outbox и приём обратных вебхуков.

События пишутся в БД вместе с бизнес-операцией, а Celery-задача отправляет
их в notification-сервис. Гарантия — at-least-once: при падении после
отправки событие может уйти повторно (notification-сервис дедуплицирует
по event_id).
"""

from __future__ import annotations

import json
import logging
import uuid
from typing import Any

import httpx
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.repositories.outbox import NotificationOutboxRepository
from app.security.webhooks import sign_payload
from app.services.exceptions import NotFoundError
from app.utils.datetime_utils import now_utc

logger = logging.getLogger(__name__)

# Порог только для громкого лога. Событие НЕ отбрасывается: at-least-once
# требует бесконечных повторов с backoff, пока notification-сервис не примет
# его. Ручной разбор ошибок каналов ведёт notification-сервис.
MAX_DELIVERY_ATTEMPTS = 5


class NotificationDispatcherService:
    """Отправляет накопленные outbox-события в notification-сервис."""

    def __init__(
        self,
        session: AsyncSession,
        outbox_repo: NotificationOutboxRepository,
    ) -> None:
        """Принимает сессию и outbox-репозиторий."""
        self.session = session
        self.outbox_repo = outbox_repo

    @staticmethod
    def _encode(event) -> tuple[bytes, dict[str, str]]:
        """Собирает тело и заголовки подписанного HTTP-запроса."""
        body_dict: dict[str, Any] = {
            "event_id": str(event.id),
            "event_type": event.event_type,
            "aggregate_id": event.aggregate_id,
            "payload": event.payload,
            "attempt": event.attempts + 1,
        }
        body = json.dumps(body_dict, ensure_ascii=False, separators=(",", ":"), default=str).encode("utf-8")
        headers = {
            "Content-Type": "application/json",
            "X-Signature": sign_payload(body),
            "X-Event-Id": str(event.id),
        }
        return body, headers

    async def dispatch_batch(self, *, limit: int = 50) -> dict[str, int]:
        """Отправляет пачку событий; возвращает статистику."""
        stats = {"sent": 0, "failed": 0, "retrying": 0}
        events = await self.outbox_repo.fetch_pending(limit=limit)
        if not events:
            await self.session.rollback()
            return stats

        # Критично: fetch_pending берёт FOR UPDATE SKIP LOCKED, но держать
        # блокировку во время сетевого вызова нельзя. notification-сервис
        # синхронно вызывает наш же callback и обновляет эту же строку —
        # иначе получаем самоблокировку до таймаута HTTP. Коммитим выборку,
        # чтобы отпустить блокировки (гарантия доставки — at-least-once).
        await self.session.commit()

        url = f"{settings.notification_service_url.rstrip('/')}/notifications/v1/dispatch"
        async with httpx.AsyncClient(timeout=10.0) as client:
            for event in events:
                body, headers = self._encode(event)
                try:
                    response = await client.post(url, content=body, headers=headers)
                    response.raise_for_status()
                    await self.outbox_repo.mark_sent(event.id, now=now_utc())
                    stats["sent"] += 1
                except Exception as exc:  # noqa: BLE001 — фиксируем любую ошибку доставки
                    attempts = event.attempts + 1
                    error = f"{type(exc).__name__}: {exc}"
                    # ИЗМЕНЕНО: не отбрасываем событие. После порога пишем
                    # error в лог, но продолжаем повторять с backoff.
                    await self.outbox_repo.mark_failed(
                        event.id,
                        error=error,
                        now=now_utc(),
                        attempts=attempts,
                    )
                    stats["failed"] += 1
                    stats["retrying"] += 1
                    if attempts >= MAX_DELIVERY_ATTEMPTS:
                        logger.error(
                            "Уведомление %s всё ещё не доставлено после %s попыток, "
                            "повтор будет продолжен: %s",
                            event.id,
                            attempts,
                            error,
                        )
                    else:
                        logger.warning("Ошибка доставки уведомления %s: %s", event.id, error)
                # Фиксируем результат сразу, чтобы не держать блокировку
                # строки до конца пачки.
                await self.session.commit()
        return stats


class NotificationCallbackService:
    """Обрабатывает обратный вебхук notification-сервиса о результате доставки."""

    def __init__(self, session: AsyncSession, outbox_repo: NotificationOutboxRepository) -> None:
        """Принимает сессию и outbox-репозиторий."""
        self.session = session
        self.outbox_repo = outbox_repo

    async def handle_callback(self, payload: dict[str, Any]) -> None:
        """Сохраняет результат доставки события."""
        event_id_raw = payload.get("event_id")
        if not event_id_raw:
            raise NotFoundError("В callback не передан event_id")
        try:
            event_id = uuid.UUID(str(event_id_raw))
        except ValueError as exc:
            raise NotFoundError("Некорректный event_id") from exc

        status = str(payload.get("delivery_status", "")).lower()
        delivered = status in {"delivered", "success", "succeeded"}
        error = payload.get("error")
        updated = await self.outbox_repo.set_delivery_result(
            event_id,
            delivered=delivered,
            error=str(error) if error else None,
            now=now_utc(),
        )
        if updated is None:
            raise NotFoundError("Событие уведомления не найдено")
        await self.session.commit()
        logger.info("Callback уведомления %s: delivered=%s", event_id, delivered)
