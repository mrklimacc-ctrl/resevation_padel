"""Клиенты SMTP и Telegram с разделением постоянных и временных ошибок."""

from __future__ import annotations

import asyncio
import smtplib
from email.message import EmailMessage

import httpx

from app.config import settings
from app.templates import NotificationContent


class DeliveryError(Exception):
    """Ошибка канала с признаком, есть ли смысл повторять отправку."""

    def __init__(self, message: str, *, permanent: bool) -> None:
        """Сохраняет сообщение ошибки и её повторяемость."""
        super().__init__(message)
        self.permanent = permanent


def _send_smtp_message(
    recipient: str,
    content: NotificationContent,
    *,
    visible_to: str,
    visible_cc: str | None,
) -> None:
    """Отправляет одно SMTP-сообщение одному конвертному получателю."""
    message = EmailMessage()
    message["From"] = f"{settings.email_from_name} <{settings.email_from}>"
    message["To"] = visible_to
    if visible_cc:
        message["Cc"] = visible_cc
    message["Subject"] = content.subject
    message.set_content(content.text)
    message.add_alternative(content.html, subtype="html")

    smtp_class = smtplib.SMTP_SSL if settings.smtp_ssl else smtplib.SMTP
    try:
        with smtp_class(settings.smtp_host, settings.smtp_port, timeout=12) as smtp:
            if settings.smtp_starttls and not settings.smtp_ssl:
                smtp.starttls()
            if settings.smtp_username:
                smtp.login(settings.smtp_username, settings.smtp_password or "")
            smtp.send_message(message, from_addr=settings.email_from, to_addrs=[recipient])
    except smtplib.SMTPResponseException as exc:
        raise DeliveryError(
            f"SMTP {exc.smtp_code}: {exc.smtp_error!r}", permanent=exc.smtp_code >= 500
        ) from exc
    except (smtplib.SMTPServerDisconnected, TimeoutError, OSError) as exc:
        raise DeliveryError(f"SMTP transport: {type(exc).__name__}: {exc}", permanent=False) from exc
    except smtplib.SMTPException as exc:
        raise DeliveryError(f"SMTP error: {exc}", permanent=False) from exc


async def send_email(
    recipient: str,
    content: NotificationContent,
    *,
    visible_to: str,
    visible_cc: str | None,
) -> None:
    """Отправляет email асинхронно относительно event loop приложения."""
    await asyncio.to_thread(
        _send_smtp_message,
        recipient,
        content,
        visible_to=visible_to,
        visible_cc=visible_cc,
    )


async def send_telegram(
    http: httpx.AsyncClient,
    chat_id: str,
    text: str,
) -> None:
    """Отправляет обычный текст через Telegram Bot API."""
    token = settings.telegram_bot_notification_api_key
    if not token:
        raise DeliveryError("Telegram Bot API key is not configured", permanent=True)
    response = await http.post(
        f"{settings.telegram_api_base_url.rstrip('/')}/bot{token}/sendMessage",
        json={"chat_id": chat_id, "text": text, "disable_web_page_preview": True},
    )
    try:
        result = response.json()
    except ValueError:
        result = {}
    if response.is_success and result.get("ok") is True:
        return
    description = str(result.get("description") or response.text or "Telegram API error")[:500]
    status = int(response.status_code)
    raise DeliveryError(
        f"Telegram {status}: {description}",
        permanent=status in {400, 401, 403, 404},
    )
