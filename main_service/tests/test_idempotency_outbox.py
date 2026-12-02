"""Регрессии для идемпотентности API и повторной доставки outbox."""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime, timedelta, timezone

import jwt
import pytest
from sqlalchemy import select
from starlette.requests import Request
from starlette.responses import JSONResponse

from app.config import settings
from app.database import SessionFactory
from app.main import idempotency_middleware
from app.models import IdempotencyRecord, NotificationOutbox, OutboxStatus
from app.repositories.outbox import NotificationOutboxRepository


def _request(*, token: str, key: str, body: bytes) -> Request:
    """Создаёт минимальный ASGI-запрос к изменяющему endpoint бронирования."""
    delivered = False

    async def receive():
        nonlocal delivered
        if delivered:
            return {"type": "http.disconnect"}
        delivered = True
        return {"type": "http.request", "body": body, "more_body": False}

    return Request(
        {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": "POST",
            "scheme": "http",
            "path": "/api/v1/bookings/hold",
            "raw_path": b"/api/v1/bookings/hold",
            "query_string": b"",
            "headers": [
                (b"authorization", f"Bearer {token}".encode()),
                (b"idempotency-key", key.encode()),
                (b"content-type", b"application/json"),
            ],
            "server": ("testserver", 80),
            "client": ("testclient", 1234),
        },
        receive,
    )


def _access_token(user_id: uuid.UUID) -> str:
    """Подписывает короткоживущий access-токен, как auth-сервис."""
    now = datetime.now(timezone.utc)
    return jwt.encode(
        {
            "sub": str(user_id),
            "email": "idempotency@example.com",
            "role": "user",
            "name": "Тестовый пользователь",
            "type": "access",
            "iss": settings.jwt_issuer,
            "iat": now,
            "exp": now + timedelta(minutes=5),
        },
        settings.jwt_secret,
        algorithm=settings.jwt_algorithm,
    )


@pytest.mark.asyncio
async def test_same_idempotency_key_replays_completed_response() -> None:
    """Повтор ключа и тела возвращает исходный ответ без второго вызова endpoint."""
    token = _access_token(uuid.uuid4())
    body = b'{"court_id":"court","slot_starts":["12:00"]}'
    calls = 0

    async def endpoint(_request):
        nonlocal calls
        calls += 1
        return JSONResponse({"group_id": "original-group"}, status_code=201)

    first = await idempotency_middleware(_request(token=token, key="hold-123", body=body), endpoint)
    replay = await idempotency_middleware(_request(token=token, key="hold-123", body=body), endpoint)

    assert first.status_code == replay.status_code == 201
    assert json.loads(replay.body) == {"group_id": "original-group"}
    assert replay.headers["Idempotency-Replayed"] == "true"
    assert calls == 1


@pytest.mark.asyncio
async def test_same_idempotency_key_with_different_body_conflicts() -> None:
    """Нельзя повторно использовать ключ для другого тела запроса."""
    token = _access_token(uuid.uuid4())
    calls = 0

    async def endpoint(_request):
        nonlocal calls
        calls += 1
        return JSONResponse({"ok": True}, status_code=201)

    await idempotency_middleware(
        _request(token=token, key="hold-conflict", body=b'{"slot":1}'), endpoint
    )
    response = await idempotency_middleware(
        _request(token=token, key="hold-conflict", body=b'{"slot":2}'), endpoint
    )

    assert response.status_code == 409
    assert json.loads(response.body)["code"] == "idempotency_conflict"
    assert calls == 1


@pytest.mark.asyncio
async def test_outbox_failure_after_retry_threshold_remains_pending(session) -> None:
    """Событие не отбрасывается после порога попыток и получает отложенный retry."""
    repository = NotificationOutboxRepository(session)
    event = await repository.add(
        event_type="booking_confirmed",
        aggregate_id="group-123",
        payload={"group_id": "group-123"},
    )
    await session.commit()

    failed_at = datetime.now(timezone.utc)
    await repository.mark_failed(
        event.id,
        error="notification service unavailable",
        now=failed_at,
        attempts=12,
    )
    await session.commit()
    stored = (
        await session.execute(select(NotificationOutbox).where(NotificationOutbox.id == event.id))
    ).scalar_one()

    assert stored.status == OutboxStatus.PENDING
    assert stored.attempts == 1
    assert stored.last_error == "notification service unavailable"
    assert stored.scheduled_at >= failed_at + timedelta(seconds=3600)
