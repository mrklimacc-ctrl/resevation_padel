"""Сохраняет адресаты, дедуплицирует события и доставляет каналы независимо."""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import SessionFactory
from app.models import NotificationDelivery, NotificationRecipient
from app.providers import DeliveryError, send_email, send_telegram
from app.services.copies import NotificationCopyService
from app.templates import NotificationContent, render_booking_event, render_registration_event

logger = logging.getLogger("notification.delivery")

# ИЗМЕНЕНО: к событиям бронирования добавлены истечение холда и регистрация.
# Имя BOOKING_EVENTS сохранено, чтобы не менять контракт импорта в main.py.
BOOKING_EVENTS = {
    "booking_confirmed",
    "booking_cancelled",
    "booking_failed",
    "booking_status_changed",
    "booking_hold_expired",
    "user_registered",
}


def _now() -> datetime:
    """Возвращает время UTC для записей доставки."""
    return datetime.now(timezone.utc)


def _event_recipients(event: dict[str, Any], content: NotificationContent) -> list[dict[str, Any]]:
    """Строит адресатов только конечного пользователя.

    ИЗМЕНЕНО: раньше сюда добавлялись admin_email и telegram_admin_chat_id,
    из-за чего копия уходила на зашитый адрес. Теперь копии сохраняются в
    notification_copies и доступны через admin API, а внешние каналы
    используются только для самого пользователя.

    Старая логика (для истории):
    admin_email = settings.admin_email.strip()
    visible_to = user_email or admin_email
    visible_cc = admin_email if user_email and admin_email.lower() != user_email.lower() else None
    for recipient in dict.fromkeys(value for value in (user_email, admin_email) if value):
        ...
    admin_chat_id = (settings.telegram_admin_chat_id or "").strip()
    """
    payload = event["payload"]
    user = payload.get("user") or {}
    user_email = str(user.get("email") or "").strip()
    user_chat_id = str(user.get("telegram_chat_id") or "").strip()
    results: list[dict[str, Any]] = []

    # Конверты независимы: ошибка одного канала не заставит повторно
    # отправлять уже доставленное сообщение в другой канал.
    if user_email:
        results.append(
            {
                "channel": "email",
                "recipient": user_email,
                "subject": content.subject,
                "text_body": content.text,
                "html_body": content.html,
                "visible_to": user_email,
                "visible_cc": None,
            }
        )

    if user_chat_id:
        results.append(
            {
                "channel": "telegram",
                "recipient": user_chat_id,
                "subject": None,
                "text_body": content.text,
                "html_body": None,
                "visible_to": None,
                "visible_cc": None,
            }
        )
    return results


async def _store_delivery_rows(
    session: AsyncSession, event: dict[str, Any], recipients: list[dict[str, Any]]
) -> list[NotificationDelivery]:
    """Идемпотентно создаёт строки по event_id, каналу и получателю."""
    event_id = str(event["event_id"])
    for item in recipients:
        statement = (
            insert(NotificationDelivery)
            .values(
                event_id=event_id,
                event_type=event["event_type"],
                channel=item["channel"],
                recipient=item["recipient"],
                subject=item["subject"],
                text_body=item["text_body"],
                html_body=item["html_body"],
                visible_to=item["visible_to"],
                visible_cc=item["visible_cc"],
                status="pending",
            )
            .on_conflict_do_nothing(constraint="uq_notification_delivery_target")
        )
        await session.execute(statement)
    await session.commit()
    channels = [item["channel"] for item in recipients]
    rows = (
        await session.execute(
            select(NotificationDelivery)
            .where(NotificationDelivery.event_id == event_id)
            .where(NotificationDelivery.channel.in_(channels))
            .order_by(NotificationDelivery.channel, NotificationDelivery.recipient)
        )
    ).scalars().all()
    return list(rows)


async def _get_or_create_recipient(
    session: AsyncSession, channel: str, address: str
) -> NotificationRecipient:
    """Создаёт глобальную запись адреса или возвращает существующую."""
    base_channel = channel.removesuffix("_alert")
    statement = (
        insert(NotificationRecipient)
        .values(channel=base_channel, recipient=address)
        .on_conflict_do_nothing(constraint="uq_notification_recipient")
    )
    await session.execute(statement)
    result = await session.execute(
        select(NotificationRecipient)
        .where(NotificationRecipient.channel == base_channel)
        .where(NotificationRecipient.recipient == address)
        .with_for_update()
    )
    return result.scalar_one()


async def _deliver_one(delivery_id: Any, http: httpx.AsyncClient) -> str:
    """Отправляет одну запись, блокируя её от параллельного повтора."""
    async with SessionFactory() as session:
        row = await session.get(NotificationDelivery, delivery_id, with_for_update=True)
        if row is None:
            return "failed"
        if row.status == "sent":
            return "sent"
        if row.is_permanent:
            return "permanent_failed"

        recipient = await _get_or_create_recipient(session, row.channel, row.recipient)
        if recipient.is_disabled:
            row.status = "disabled"
            row.is_permanent = True
            row.last_error = recipient.disable_reason or "Канал получателя отключён"
            row.updated_at = _now()
            await session.commit()
            return "permanent_failed"

        row.attempts += 1
        row.status = "sending"
        row.updated_at = _now()
        try:
            if row.channel in {"email", "email_alert"}:
                is_alert = row.channel == "email_alert"
                await send_email(
                    row.recipient,
                    NotificationContent(
                        subject=row.subject or "Уведомление клуба",
                        text=row.text_body,
                        html=row.html_body or "",
                    ),
                    visible_to=row.visible_to or row.recipient,
                    visible_cc=None if is_alert else row.visible_cc,
                )
            elif row.channel in {"telegram", "telegram_alert"}:
                await send_telegram(http, row.recipient, row.text_body)
            else:
                raise DeliveryError(f"Неизвестный канал: {row.channel}", permanent=True)
        except DeliveryError as exc:
            row.last_error = str(exc)[:2000]
            row.is_permanent = exc.permanent
            row.status = "permanent_failed" if exc.permanent else "pending"
            if exc.permanent:
                recipient.is_disabled = True
                recipient.disable_reason = row.last_error
                recipient.updated_at = _now()
            row.updated_at = _now()
            await session.commit()
            logger.warning(
                "Сбой доставки event_id=%s channel=%s permanent=%s: %s",
                row.event_id,
                row.channel,
                exc.permanent,
                exc,
            )
            return "permanent_failed" if exc.permanent else "failed"
        except (httpx.RequestError, TimeoutError, OSError) as exc:
            row.last_error = f"{type(exc).__name__}: {exc}"[:2000]
            row.status = "pending"
            row.updated_at = _now()
            await session.commit()
            logger.warning("Временный сбой канала event_id=%s: %s", row.event_id, exc)
            return "failed"

        row.status = "sent"
        row.is_permanent = False
        row.last_error = None
        row.delivered_at = _now()
        row.updated_at = _now()
        await session.commit()
        logger.info(
            "Доставлено event_id=%s type=%s channel=%s recipient=%s",
            row.event_id,
            row.event_type,
            row.channel,
            row.recipient,
        )
        return "sent"


async def dispatch_event(event: dict[str, Any], http: httpx.AsyncClient) -> dict[str, Any]:
    """Рендерит событие и повторяет только недоставленные направления."""
    event_type = str(event.get("event_type") or "")
    if event_type not in BOOKING_EVENTS:
        raise ValueError(f"Неизвестный тип события: {event_type}")
    payload = event.get("payload") or {}
    content = (
        render_registration_event(payload)
        if event_type == "user_registered"
        else render_booking_event(event_type, payload)
    )
    recipients = _event_recipients(event, content)
    # ИЗМЕНЕНО: сначала архивируем копию для админ-панели, затем доставляем
    # пользователю. Копия хранится даже при отсутствии получателя, чтобы
    # администратор увидел проблемное событие.
    await NotificationCopyService().store_event_copy(event, content, recipients)
    if not recipients:
        raise ValueError("Не задан ни один получатель уведомления")

    async with SessionFactory() as session:
        rows = await _store_delivery_rows(session, event, recipients)
    results = [await _deliver_one(row.id, http) for row in rows]
    failed = results.count("failed")
    permanent = results.count("permanent_failed")
    async with SessionFactory() as session:
        error_rows = list(
            (
                await session.execute(
                    select(NotificationDelivery)
                    .where(NotificationDelivery.event_id == str(event["event_id"]))
                    .where(NotificationDelivery.channel.in_(["email", "telegram"]))
                    .where(NotificationDelivery.status.in_(["pending", "permanent_failed", "disabled"]))
                )
            ).scalars().all()
        )

    # Постоянный отказ и исчерпание retry-попыток фиксируются в журнале и
    # архивируются в notification_copies для разбора в админ-панели.
    attempt = max(1, int(event.get("attempt") or 1))
    if permanent or (failed and attempt >= 5):
        await _notify_operator(event)
    return {
        "sent": results.count("sent"),
        "failed": failed,
        "permanent_failed": permanent,
        "complete": failed == 0 and permanent == 0,
        "errors": [
            f"{row.channel} → {row.recipient}: {row.last_error or row.status}"
            for row in error_rows
        ],
    }


async def _notify_operator(event: dict[str, Any]) -> None:
    """Архивирует служебную ошибку доставки для админ-панели.

    ИЗМЕНЕНО: раньше здесь создавалась запись email_alert/telegram_alert и
    она отправлялась на ADMIN_EMAIL или TELEGRAM_ADMIN_CHAT_ID. Теперь
    внешняя администраторская копия не отправляется: ошибка сохраняется в
    notification_copies с kind=delivery_error и видна через admin API.

    Старый код (для истории):
    use_telegram = bool(settings.telegram_admin_chat_id) and "email" in failed_channels
    channel = "telegram_alert" if use_telegram else "email_alert"
    address = settings.telegram_admin_chat_id if use_telegram else settings.admin_email
    ... insert(NotificationDelivery).values(channel=channel, recipient=str(address), ...)
    """
    async with SessionFactory() as session:
        error_rows = list(
            (
                await session.execute(
                    select(NotificationDelivery)
                    .where(NotificationDelivery.event_id == str(event["event_id"]))
                    .where(NotificationDelivery.channel.in_(["email", "telegram"]))
                    .where(NotificationDelivery.status.in_(["pending", "permanent_failed", "disabled"]))
                )
            ).scalars().all()
        )
    if not error_rows:
        return
    await NotificationCopyService().store_delivery_error(event, error_rows)
