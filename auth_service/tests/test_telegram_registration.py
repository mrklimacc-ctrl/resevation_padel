"""Проверки Telegram-подтверждения регистрации и сохранения chat_id."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

import httpx
import pytest
from sqlalchemy import func, select

from app.config import settings
from app.database import SessionFactory
from app.models import AuthEvent, PendingTelegramRegistration, User, UserRole
from app.security.passwords import hash_password
from app.security.tokens import decode_token
from app.services import telegram_registration
from app import telegram_worker


@pytest.fixture(autouse=True)
def fake_telegram_config(monkeypatch):
    """Использует тестовые настройки и не зависит от настоящего Bot API."""
    monkeypatch.setattr(settings, "telegram_bot_notification_api_key", "unit-test-token")
    monkeypatch.setattr(settings, "telegram_bot_username", "PadelCentreNotificationBot")


async def _start_registration(client, *, email="telegram@example.com"):
    """Создаёт заявку через публичный HTTP-контракт формы регистрации."""
    return await client.post(
        "/auth/v1/register/telegram/start",
        json={
            "email": email,
            "password": "Player123",
            "first_name": "Тест",
            "last_name": "Игрок",
        },
    )


@pytest.mark.asyncio
async def test_start_registration_creates_pending_request_and_deep_link(client):
    """До Telegram Start аккаунт не создаётся, а заявка имеет короткий TTL."""
    response = await _start_registration(client)
    assert response.status_code == 202, response.text
    data = response.json()
    assert data["telegram_url"].startswith("https://t.me/PadelCentreNotificationBot?start=")
    token = data["verification_token"]
    assert len(token) == 32

    expires_at = datetime.fromisoformat(data["expires_at"].replace("Z", "+00:00"))
    assert timedelta(minutes=14) < expires_at - datetime.now(timezone.utc) < timedelta(minutes=16)
    status = await client.post(
        "/auth/v1/register/telegram/status", json={"verification_token": token}
    )
    assert status.json() == {"status": "pending"}

    async with SessionFactory() as session:
        assert await session.scalar(select(func.count()).select_from(User)) == 0
        pending = (await session.execute(select(PendingTelegramRegistration))).scalar_one()
        assert pending.token_hash != token
        assert len(pending.token_hash) == 64


@pytest.mark.asyncio
async def test_telegram_confirmation_creates_user_and_persists_chat_id(client):
    """Подтверждённый update создаёт учётку и даёт использовать chat_id."""
    response = await _start_registration(client)
    token = response.json()["verification_token"]

    assert await telegram_registration._complete_registration(token, "987654321", "player_tg") == "confirmed"
    status = await client.post(
        "/auth/v1/register/telegram/status", json={"verification_token": token}
    )
    assert status.json() == {"status": "confirmed"}

    login = await client.post(
        "/auth/v1/login", json={"email": "telegram@example.com", "password": "Player123"}
    )
    assert login.status_code == 200, login.text
    user = login.json()["user"]
    assert user["telegram_chat_id"] == "987654321"
    assert user["telegram_username"] == "player_tg"
    assert decode_token(login.json()["access_token"], "access")["telegram_chat_id"] == "987654321"

    async with SessionFactory() as session:
        assert await session.scalar(select(func.count()).select_from(User)) == 1
        assert await session.scalar(
            select(func.count()).select_from(AuthEvent).where(AuthEvent.event_type == "register")
        ) == 1


@pytest.mark.asyncio
async def test_duplicate_telegram_update_is_idempotent(client):
    """Повторное получение одного deep link не создаёт второй аккаунт."""
    response = await _start_registration(client)
    token = response.json()["verification_token"]

    first = await telegram_registration._complete_registration(token, "987654321", "player_tg")
    second = await telegram_registration._complete_registration(token, "987654321", "player_tg")
    assert first == second == "confirmed"
    async with SessionFactory() as session:
        assert await session.scalar(select(func.count()).select_from(User)) == 1
        assert await session.scalar(select(func.count()).select_from(AuthEvent)) == 1


@pytest.mark.asyncio
async def test_expired_and_unknown_registration_tokens_are_rejected(client):
    """Истёкший и неизвестный токены не создают пользователя."""
    response = await _start_registration(client)
    token = response.json()["verification_token"]
    async with SessionFactory() as session:
        pending = (await session.execute(select(PendingTelegramRegistration))).scalar_one()
        pending.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        await session.commit()

    assert await telegram_registration._complete_registration(token, "987654321", "player_tg") == "expired"
    status = await client.post(
        "/auth/v1/register/telegram/status", json={"verification_token": token}
    )
    invalid = await client.post(
        "/auth/v1/register/telegram/status", json={"verification_token": "x" * 32}
    )
    assert status.json() == {"status": "expired"}
    assert invalid.json() == {"status": "invalid"}
    async with SessionFactory() as session:
        assert await session.scalar(select(func.count()).select_from(User)) == 0


@pytest.mark.asyncio
async def test_chat_id_cannot_be_bound_to_two_users(client):
    """Один Telegram private chat не может подтвердить два аккаунта."""
    async with SessionFactory() as session:
        session.add(
            User(
                email="existing@example.com",
                first_name="Существующий",
                last_name="Игрок",
                password_hash=hash_password("Player123"),
                telegram_chat_id="987654321",
                role=UserRole.USER,
                is_active=True,
            )
        )
        await session.commit()
    response = await _start_registration(client)
    token = response.json()["verification_token"]

    assert await telegram_registration._complete_registration(token, "987654321", "player_tg") == "chat_in_use"
    async with SessionFactory() as session:
        assert await session.scalar(select(func.count()).select_from(User)) == 1


@pytest.mark.asyncio
async def test_start_rejects_existing_account_and_active_pending_request(client):
    """Нельзя повторно зарегистрировать email или открыть вторую заявку."""
    existing = await client.post(
        "/auth/v1/register",
        json={
            "email": "existing@example.com",
            "password": "Player123",
            "first_name": "Тест",
            "last_name": "Игрок",
        },
    )
    assert existing.status_code == 201
    duplicate_user = await _start_registration(client, email="existing@example.com")
    assert duplicate_user.status_code == 409

    first = await _start_registration(client)
    second = await _start_registration(client)
    assert first.status_code == 202
    assert second.status_code == 409


@pytest.mark.asyncio
async def test_start_replaces_expired_pending_request(client):
    """Для того же email можно запросить новую ссылку после истечения старой."""
    first = await _start_registration(client)
    first_token = first.json()["verification_token"]
    async with SessionFactory() as session:
        pending = (await session.execute(select(PendingTelegramRegistration))).scalar_one()
        pending.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        await session.commit()

    second = await _start_registration(client)
    second_token = second.json()["verification_token"]
    assert second.status_code == 202
    assert second_token != first_token
    assert await telegram_registration._complete_registration(
        first_token, "987654321", "player_tg"
    ) == "invalid"
    status = await client.post(
        "/auth/v1/register/telegram/status", json={"verification_token": second_token}
    )
    assert status.json() == {"status": "pending"}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status", "reply"),
    [
        ("confirmed", "аккаунт клуба создан"),
        ("expired", "истекла"),
        ("invalid", "недействительна"),
        ("chat_in_use", "привязан к другому"),
        ("email_in_use", "уже существует"),
    ],
)
async def test_private_start_link_gets_status_reply(monkeypatch, status, reply):
    """Бот отдаёт понятный ответ для каждого результата подтверждения."""
    complete = AsyncMock(return_value=status)
    send = AsyncMock()
    monkeypatch.setattr(telegram_registration, "_complete_registration", complete)
    monkeypatch.setattr(telegram_registration, "_send_message", send)
    token = "a" * 32
    update = {
        "message": {
            "text": f"/start@PadelCentreNotificationBot {token}",
            "chat": {"id": 987, "type": "private"},
            "from": {"id": 987, "username": "player_tg"},
        }
    }

    await telegram_registration._handle_update(AsyncMock(), update)

    complete.assert_awaited_once_with(token, "987", "player_tg")
    assert reply in send.await_args.args[2]


@pytest.mark.asyncio
async def test_group_start_is_ignored_and_private_unrecognized_text_gets_help(monkeypatch):
    """Групповой чат не привязывается, а обычное личное сообщение даёт инструкцию."""
    send = AsyncMock()
    complete = AsyncMock()
    monkeypatch.setattr(telegram_registration, "_send_message", send)
    monkeypatch.setattr(telegram_registration, "_complete_registration", complete)
    client = AsyncMock()

    await telegram_registration._handle_update(
        client,
        {"message": {"text": "/start " + "a" * 32, "chat": {"id": -100, "type": "group"}}},
    )
    await telegram_registration._handle_update(
        client,
        {
            "message": {
                "text": "Привет",
                "chat": {"id": 987, "type": "private"},
                "from": {"id": 987},
            }
        },
    )

    complete.assert_not_awaited()
    send.assert_awaited_once()
    assert "откройте ссылку" in send.await_args.args[2]


@pytest.mark.asyncio
async def test_message_sender_must_match_private_chat(monkeypatch):
    """Update с несовпадающими sender/chat id игнорируется."""
    send = AsyncMock()
    monkeypatch.setattr(telegram_registration, "_send_message", send)
    await telegram_registration._handle_update(
        AsyncMock(),
        {
            "message": {
                "text": "/start " + "a" * 32,
                "chat": {"id": 987, "type": "private"},
                "from": {"id": 654},
            }
        },
    )
    send.assert_not_awaited()


@pytest.mark.asyncio
async def test_bot_reply_handles_missing_token_transport_error_and_http_error(monkeypatch):
    """Отправка ответа не раскрывает token и не останавливает worker при сбое сети."""
    client = AsyncMock()
    monkeypatch.setattr(settings, "telegram_bot_notification_api_key", None)
    await telegram_registration._send_message(client, "123", "ok")
    client.post.assert_not_awaited()

    monkeypatch.setattr(settings, "telegram_bot_notification_api_key", "unit-test-token")
    client.post.side_effect = httpx.ConnectError("offline")
    await telegram_registration._send_message(client, "123", "ok")

    response = AsyncMock()
    response.is_success = False
    response.status_code = 502
    client.post.side_effect = None
    client.post.return_value = response
    await telegram_registration._send_message(client, "123", "ok")
    assert client.post.await_count == 2


@pytest.mark.asyncio
async def test_worker_without_token_stops_cleanly(monkeypatch):
    """Без настройки бота процесс не делает сетевые запросы."""
    monkeypatch.setattr(settings, "telegram_bot_notification_api_key", None)
    await telegram_registration.run_registration_bot()


@pytest.mark.asyncio
async def test_worker_polls_updates_and_cancels_cleanly(monkeypatch):
    """Worker long-poll-ит updates, не включая настоящий Telegram API."""
    calls = 0
    monkeypatch.setattr(settings, "telegram_bot_notification_api_key", "unit-test-token")
    handle = AsyncMock()
    monkeypatch.setattr(telegram_registration, "_handle_update", handle)

    class Response:
        """Минимальный ответ Telegram API для polling-теста."""

        def raise_for_status(self):
            """Успешный ответ не выбрасывает ошибку статуса."""

        def json(self):
            """Возвращает пустую очередь updates."""
            return {"ok": True, "result": []}

    class Client:
        """Подменяет внешний Telegram API до отмены polling-задачи."""

        def __init__(self, *args, **kwargs):
            """Принимает timeout, как настоящий httpx.AsyncClient."""

        async def __aenter__(self):
            """Возвращает fake HTTP-клиент."""
            return self

        async def __aexit__(self, *args):
            """Закрывает fake HTTP-клиент."""

        async def get(self, *args, **kwargs):
            """Возвращает пустой ответ один раз и затем отменяет worker."""
            nonlocal calls
            calls += 1
            if calls == 1:
                return Response()
            raise asyncio.CancelledError

    monkeypatch.setattr(telegram_registration.httpx, "AsyncClient", Client)
    with pytest.raises(asyncio.CancelledError):
        await telegram_registration.run_registration_bot()
    assert calls == 2
    handle.assert_not_awaited()


@pytest.mark.asyncio
async def test_worker_entrypoint_closes_database_pool(monkeypatch):
    """Точка входа worker освобождает пул после остановки polling."""
    run = AsyncMock()
    dispose = AsyncMock()
    monkeypatch.setattr(telegram_worker, "run_registration_bot", run)
    monkeypatch.setattr(telegram_worker, "dispose_engine", dispose)

    await telegram_worker.main()

    run.assert_awaited_once()
    dispose.assert_awaited_once()
