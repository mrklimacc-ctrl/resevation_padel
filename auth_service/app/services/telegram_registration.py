"""Обработка одноразовых Telegram-ссылок для подтверждения регистрации."""

from __future__ import annotations

import asyncio
import hashlib
import logging
import re
from datetime import datetime, timezone

import httpx
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.config import settings
from app.database import SessionFactory
from app.models import AuthEvent, AuthEventType, PendingTelegramRegistration, User, UserRole
from app.services.registration_outbox import enqueue_registration

logger = logging.getLogger(__name__)
_START_TOKEN = re.compile(r"^/start(?:@\w+)?\s+([A-Za-z0-9_-]{20,64})\s*$")


async def _complete_registration(token: str, chat_id: str, username: str | None) -> str:
    """Создаёт аккаунт один раз и сохраняет подтверждённый личный Telegram chat."""
    token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
    async with SessionFactory() as session:
        result = await session.execute(
            select(PendingTelegramRegistration)
            .where(PendingTelegramRegistration.token_hash == token_hash)
            .with_for_update()
        )
        pending = result.scalar_one_or_none()
        if pending is None:
            return "invalid"
        if pending.confirmed_at is not None:
            return "confirmed"
        now = datetime.now(timezone.utc)
        if pending.expires_at <= now:
            return "expired"

        existing_chat = await session.execute(
            select(User.id).where(User.telegram_chat_id == chat_id)
        )
        if existing_chat.scalar_one_or_none() is not None:
            return "chat_in_use"

        user = User(
            email=pending.email,
            first_name=pending.first_name,
            last_name=pending.last_name,
            password_hash=pending.password_hash,
            telegram_username=(username or "").strip().lstrip("@") or None,
            telegram_chat_id=chat_id,
            role=UserRole.USER,
            is_active=True,
        )
        session.add(user)
        pending.confirmed_at = now
        try:
            await session.flush()
            # ИЗМЕНЕНО: регистрация через Telegram тоже создаёт auth-outbox
            # событие в той же транзакции.
            await enqueue_registration(session, user)
            session.add(
                AuthEvent(
                    user_id=user.id,
                    email_attempted=user.email,
                    event_type=AuthEventType.REGISTER,
                    success=True,
                    ip_address=pending.ip_address,
                    user_agent=pending.user_agent,
                    details="telegram confirmed",
                )
            )
            await session.commit()
        except IntegrityError:
            await session.rollback()
            logger.info("Telegram registration conflicted with an existing account")
            return "email_in_use"
    logger.info("Telegram registration confirmed for user_id=%s", user.id)
    return "confirmed"


async def _send_message(client: httpx.AsyncClient, chat_id: str, message: str) -> None:
    """Отправляет короткое подтверждение или ошибку в личный чат."""
    token = settings.telegram_bot_notification_api_key
    if not token:
        return
    try:
        response = await client.post(
            f"https://api.telegram.org/bot{token}/sendMessage",
            json={"chat_id": chat_id, "text": message, "disable_web_page_preview": True},
        )
        if not response.is_success:
            logger.warning("Ответ Telegram о регистрации вернул HTTP %s", response.status_code)
    except httpx.RequestError as exc:
        logger.warning("Сбой отправки ответа Telegram: %s", type(exc).__name__)


async def _handle_update(client: httpx.AsyncClient, update: dict) -> None:
    """Обрабатывает /start-ссылки только из личных чатов с ботом."""
    message = update.get("message") or {}
    chat = message.get("chat") or {}
    sender = message.get("from") or {}
    chat_id = str(chat.get("id") or "")
    if chat.get("type") != "private" or not chat_id or str(sender.get("id") or "") != chat_id:
        return
    message_text = str(message.get("text") or "")
    match = _START_TOKEN.fullmatch(message_text)
    if not match:
        await _send_message(
            client,
            chat_id,
            "Чтобы подтвердить регистрацию, откройте ссылку с сайта клуба и нажмите Start.",
        )
        return

    status = await _complete_registration(
        match.group(1),
        chat_id,
        str(sender.get("username") or "") or None,
    )
    replies = {
        "confirmed": "Telegram подтверждён, аккаунт клуба создан. Вернитесь на сайт и войдите.",
        "expired": "Ссылка регистрации истекла. Вернитесь на сайт и начните регистрацию заново.",
        "invalid": "Ссылка регистрации недействительна. Запросите новую на сайте клуба.",
        "chat_in_use": "Этот Telegram уже привязан к другому аккаунту клуба.",
        "email_in_use": "Аккаунт с этим email уже существует. Войдите на сайт или используйте другой email.",
    }
    await _send_message(client, chat_id, replies[status])


async def run_registration_bot() -> None:
    """Получает Telegram updates long polling-ом до остановки worker."""
    token = settings.telegram_bot_notification_api_key
    if not token:
        logger.warning("Подтверждение регистрации Telegram выключено: не задан токен бота")
        return

    endpoint = f"https://api.telegram.org/bot{token}/getUpdates"
    offset: int | None = None
    async with httpx.AsyncClient(timeout=httpx.Timeout(35.0, connect=5.0)) as client:
        while True:
            params: dict[str, str | int] = {"timeout": 25, "allowed_updates": '["message"]'}
            if offset is not None:
                params["offset"] = offset
            try:
                response = await client.get(endpoint, params=params)
                response.raise_for_status()
                data = response.json()
                if not data.get("ok"):
                    description = str(data.get("description") or "ошибка API")[:200]
                    logger.warning("Telegram getUpdates: %s", description.replace(token, "<скрыто>"))
                    await asyncio.sleep(3)
                    continue
                for update in data.get("result", []):
                    await _handle_update(client, update)
                    offset = int(update.get("update_id", 0)) + 1
            except asyncio.CancelledError:
                raise
            except httpx.HTTPStatusError as exc:
                logger.warning("Telegram getUpdates вернул HTTP %s", exc.response.status_code)
                await asyncio.sleep(3)
            except Exception as exc:  # noqa: BLE001 — держим polling живым при сбоях БД/API
                logger.warning("Сбой Telegram polling: %s", type(exc).__name__)
                await asyncio.sleep(3)
