"""Контрактные проверки HTTP API сервиса аутентификации."""

from __future__ import annotations

import pytest


def bearer(token: str) -> dict[str, str]:
    """Формирует заголовок авторизации для контрактного запроса."""
    return {"Authorization": f"Bearer {token}"}


@pytest.mark.asyncio
async def test_health_and_request_id(client):
    """Health сообщает готовность, а каждый HTTP-ответ имеет request id."""
    response = await client.get("/auth/v1/health", headers={"X-Request-ID": "test-request-1"})
    assert response.status_code == 200
    assert response.json()["status"] == "ok"
    assert response.json()["service"] == "auth-service"
    assert response.headers["X-Request-ID"] == "test-request-1"


@pytest.mark.asyncio
async def test_registration_normalizes_identity_and_returns_safe_token_pair(client):
    """Регистрация принимает кириллицу, нормализует идентификаторы и не раскрывает пароль."""
    response = await client.post(
        "/auth/v1/register",
        json={
            "email": "  PLAYER+test@Example.com ",
            "password": "Player123",
            "first_name": "  Мария  ",
            "last_name": "  Иванова  ",
            "telegram_username": " @maria_test ",
        },
    )
    assert response.status_code == 201, response.text
    data = response.json()
    assert data["user"]["email"] == "player+test@example.com"
    assert data["user"]["first_name"] == "Мария"
    assert data["user"]["last_name"] == "Иванова"
    assert data["user"]["telegram_username"] == "maria_test"
    assert data["user"]["role"] == "user"
    assert data["token_type"].lower() == "bearer"
    assert data["expires_in"] > 0
    assert data["access_token"] and data["refresh_token"]
    assert "password" not in data["user"]
    assert "password_hash" not in data["user"]


@pytest.mark.asyncio
async def test_registration_accepts_injection_like_names_as_inert_text(client):
    """SQL/HTML-подобные имена и Telegram-строки остаются данными, не кодом."""
    hostile_name = "'); DROP TABLE users; -- <script>alert(1)</script>"
    hostile_telegram = "@x'); DROP TABLE auth_events; --"
    response = await client.post(
        "/auth/v1/register",
        json={
            "email": "safe@example.com",
            "password": "Player123",
            "first_name": hostile_name,
            "last_name": "O'Connor --",
            "telegram_username": hostile_telegram,
        },
    )
    assert response.status_code == 201, response.text
    user = response.json()["user"]
    assert user["first_name"] == hostile_name
    assert user["last_name"] == "O'Connor --"
    assert user["telegram_username"] == hostile_telegram[1:]
    profile = await client.get("/auth/v1/users/me", headers=bearer(response.json()["access_token"]))
    assert profile.status_code == 200
    assert profile.json()["first_name"] == hostile_name
    duplicate = await client.post(
        "/auth/v1/register",
        json={
            "email": "second@example.com",
            "password": "Player123",
            "first_name": "Normal",
            "last_name": "User",
        },
    )
    assert duplicate.status_code == 201, duplicate.text


@pytest.mark.asyncio
async def test_registration_rejects_duplicate_email_without_leaking_details(client, registered_user):
    """Email уникален без учёта регистра, конфликт не возвращает секреты."""
    response = await client.post(
        "/auth/v1/register",
        json={
            "email": "PLAYER@EXAMPLE.COM",
            "password": "Different123",
            "first_name": "Другой",
            "last_name": "Человек",
        },
    )
    assert response.status_code == 409
    assert "password" not in response.text.lower()
    assert registered_user["user"]["email"] == "player@example.com"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "email",
    ["", "plain-address", "x@", "x@@example.com", "x@example..com", "x@example.com\nBcc:x@y.com", "' OR 1=1 --"],
)
async def test_registration_rejects_malformed_or_hostile_email(client, email):
    """Email разбирается как адрес, а не принимает произвольную строку/инъекцию."""
    response = await client.post(
        "/auth/v1/register",
        json={"email": email, "password": "Player123", "first_name": "Имя", "last_name": "Фамилия"},
    )
    assert response.status_code == 422


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "password",
    ["short1A", "12345678", "abcdefgh", "пароль123А", "Abcdef12!", "A" * 129 + "1"],
)
async def test_registration_rejects_passwords_outside_policy(client, password):
    """Пароль требует длину 8–128, латиницу и цифры без посторонних символов."""
    response = await client.post(
        "/auth/v1/register",
        json={"email": "password@example.com", "password": password, "first_name": "Имя", "last_name": "Фамилия"},
    )
    assert response.status_code == 422


@pytest.mark.asyncio
async def test_maximum_password_length_is_accepted(client):
    """Граничный пароль длиной 128 символов допустим и пригоден для входа."""
    password = "A" * 127 + "1"
    registered = await client.post(
        "/auth/v1/register",
        json={"email": "long-password@example.com", "password": password, "first_name": "Имя", "last_name": "Фамилия"},
    )
    assert registered.status_code == 201, registered.text
    login = await client.post(
        "/auth/v1/login", json={"email": "long-password@example.com", "password": password}
    )
    assert login.status_code == 200


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "payload",
    [
        {"email": "names@example.com", "password": "Player123", "first_name": "", "last_name": "X"},
        {"email": "names@example.com", "password": "Player123", "first_name": "X", "last_name": " "},
        {"email": "names@example.com", "password": "Player123", "first_name": "12345", "last_name": "X"},
        {"email": "names@example.com", "password": "Player123", "first_name": "😀", "last_name": "X"},
        {"email": "names@example.com", "password": "Player123", "first_name": "ქართული", "last_name": "X"},
        {"email": "names@example.com", "password": "Player123", "first_name": "X", "last_name": "!!!"},
        {"email": "names@example.com", "password": "Player123", "first_name": "И" * 101, "last_name": "X"},
        {"email": "names@example.com", "password": "Player123", "first_name": "X", "last_name": "Ф" * 101},
        {"email": "names@example.com", "password": "Player123", "first_name": "X", "last_name": "Y", "telegram_username": "t" * 101},
        {"email": "names@example.com", "password": "Player123", "first_name": ["не строка"], "last_name": "Y"},
    ],
)
async def test_registration_rejects_invalid_profile_field_shapes_and_lengths(client, payload):
    """Имена и Telegram handle ограничены типом, непустым значением и длиной."""
    response = await client.post("/auth/v1/register", json=payload)
    assert response.status_code == 422


@pytest.mark.asyncio
async def test_login_is_case_insensitive_and_failed_credentials_are_generic(client, registered_user):
    """Вход нормализует email и не различает неизвестного пользователя и неверный пароль."""
    success = await client.post(
        "/auth/v1/login", json={"email": " PLAYER@EXAMPLE.COM ", "password": "Player123"}
    )
    assert success.status_code == 200, success.text
    assert success.json()["user"]["id"] == registered_user["user"]["id"]
    assert success.json()["access_token"] != registered_user["access_token"]
    wrong_password = await client.post(
        "/auth/v1/login", json={"email": "player@example.com", "password": "WrongPass123"}
    )
    unknown_email = await client.post(
        "/auth/v1/login", json={"email": "missing@example.com", "password": "WrongPass123"}
    )
    assert wrong_password.status_code == unknown_email.status_code == 401
    assert wrong_password.json()["message"] == unknown_email.json()["message"]


@pytest.mark.asyncio
async def test_refresh_rotates_token_and_rejects_reuse(client, registered_user):
    """Refresh выдаёт новую пару, старый refresh нельзя использовать повторно."""
    response = await client.post(
        "/auth/v1/refresh", json={"refresh_token": registered_user["refresh_token"]}
    )
    assert response.status_code == 200, response.text
    rotated = response.json()
    assert rotated["access_token"] != registered_user["access_token"]
    assert rotated["refresh_token"] != registered_user["refresh_token"]
    reused = await client.post(
        "/auth/v1/refresh", json={"refresh_token": registered_user["refresh_token"]}
    )
    assert reused.status_code == 401


@pytest.mark.asyncio
async def test_refresh_rejects_access_token_and_malformed_token(client, registered_user):
    """Нельзя передать access JWT вместо refresh или произвольный токен."""
    for token in (registered_user["access_token"], "not-a-token-at-all"):
        response = await client.post("/auth/v1/refresh", json={"refresh_token": token})
        assert response.status_code == 401


@pytest.mark.asyncio
async def test_profile_update_preserves_unicode_and_blocks_role_escalation(client, registered_user):
    """Профиль меняется с кириллицей, Telegram нормализуется, роль нельзя повысить."""
    headers = bearer(registered_user["access_token"])
    response = await client.patch(
        "/auth/v1/users/me",
        headers=headers,
        json={"first_name": " Елизавета ", "last_name": "Смирнова", "telegram_username": "@новый_ник"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["first_name"] == "Елизавета"
    assert response.json()["last_name"] == "Смирнова"
    assert response.json()["telegram_username"] == "новый_ник"
    escalation = await client.patch(
        "/auth/v1/users/me", headers=headers, json={"role": "admin", "is_active": True}
    )
    assert escalation.status_code == 200
    assert escalation.json()["role"] == "user"


@pytest.mark.asyncio
@pytest.mark.parametrize("field,value", [("first_name", "   "), ("last_name", "123"), ("first_name", "😀"), ("last_name", "ქართული")])
async def test_profile_rejects_names_without_latin_or_cyrillic_letters(
    client, registered_user, field, value
):
    """Профиль не принимает пустые имена или строки без латинских/кириллических букв."""
    headers = bearer(registered_user["access_token"])
    before = (await client.get("/auth/v1/users/me", headers=headers)).json()
    response = await client.patch("/auth/v1/users/me", headers=headers, json={field: value})
    assert response.status_code == 422
    after = (await client.get("/auth/v1/users/me", headers=headers)).json()
    assert after["first_name"] == before["first_name"]
    assert after["last_name"] == before["last_name"]


@pytest.mark.asyncio
async def test_protected_routes_reject_missing_malformed_and_revoked_tokens(client, registered_user):
    """Защищённые маршруты требуют активный bearer access-токен."""
    path = "/auth/v1/users/me"
    for headers in ({}, {"Authorization": "Basic abc"}, {"Authorization": "Bearer invalid"}):
        response = await client.get(path, headers=headers)
        assert response.status_code == 401
    logout = await client.post(
        "/auth/v1/logout",
        headers=bearer(registered_user["access_token"]),
        json={"refresh_token": registered_user["refresh_token"]},
    )
    assert logout.status_code == 200
    after_logout = await client.get(path, headers=bearer(registered_user["access_token"]))
    assert after_logout.status_code == 401
    reused_refresh = await client.post(
        "/auth/v1/refresh", json={"refresh_token": registered_user["refresh_token"]}
    )
    assert reused_refresh.status_code == 401


@pytest.mark.asyncio
async def test_logout_all_sessions_revokes_multiple_devices(client, registered_user):
    """Выход со всех устройств отзывает обе выданные access-сессии."""
    second = await client.post(
        "/auth/v1/login", json={"email": "player@example.com", "password": "Player123"}
    )
    assert second.status_code == 200
    logout = await client.post(
        "/auth/v1/logout",
        headers=bearer(registered_user["access_token"]),
        json={"all_sessions": True},
    )
    assert logout.status_code == 200
    for pair in (registered_user, second.json()):
        response = await client.get("/auth/v1/users/me", headers=bearer(pair["access_token"]))
        assert response.status_code == 401


@pytest.mark.asyncio
async def test_authentication_history_records_success_and_failure(client, registered_user):
    """История пользователя содержит регистрацию, успешный и неуспешный вход."""
    await client.post(
        "/auth/v1/login", json={"email": "player@example.com", "password": "Player123"}
    )
    await client.post(
        "/auth/v1/login", json={"email": "player@example.com", "password": "WrongPass123"}
    )
    response = await client.get(
        "/auth/v1/users/me/events", headers=bearer(registered_user["access_token"])
    )
    assert response.status_code == 200
    events = response.json()
    assert {event["event_type"] for event in events} >= {"register", "login"}
    assert any(event["success"] for event in events)
    assert any(not event["success"] for event in events)
    assert all(event["created_at"] for event in events)


@pytest.mark.asyncio
async def test_admin_routes_require_admin_and_support_search_updates_and_reset(
    client, registered_user, admin_user
):
    """Обычный пользователь не входит в админку, админ управляет пользователями."""
    list_path = "/auth/v1/admin/users"
    denied = await client.get(list_path, headers=bearer(registered_user["access_token"]))
    assert denied.status_code == 403
    admin_headers = bearer(admin_user["access_token"])
    listing = await client.get(list_path, headers=admin_headers, params={"query": "player", "limit": 10})
    assert listing.status_code == 200, listing.text
    assert listing.json()["total"] == 1
    target = listing.json()["items"][0]
    updated = await client.patch(
        f"/auth/v1/admin/users/{target['id']}",
        headers=admin_headers,
        json={"first_name": "Новый", "telegram_username": "@новый_handle"},
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["first_name"] == "Новый"
    assert updated.json()["telegram_username"] == "новый_handle"
    reset = await client.post(
        f"/auth/v1/admin/users/{target['id']}/reset-password",
        headers=admin_headers,
        json={"new_password": "FreshPass456"},
    )
    assert reset.status_code == 200
    old_login = await client.post(
        "/auth/v1/login", json={"email": "player@example.com", "password": "Player123"}
    )
    new_login = await client.post(
        "/auth/v1/login", json={"email": "player@example.com", "password": "FreshPass456"}
    )
    assert old_login.status_code == 401
    assert new_login.status_code == 200
    events = await client.get(f"{list_path}/{target['id']}/events", headers=admin_headers)
    assert events.status_code == 200


@pytest.mark.asyncio
async def test_admin_can_disable_user_and_revokes_their_session(client, registered_user, admin_user):
    """Блокировка аккаунта снимает действующую сессию пользователя."""
    user_id = registered_user["user"]["id"]
    response = await client.patch(
        f"/auth/v1/admin/users/{user_id}",
        headers=bearer(admin_user["access_token"]),
        json={"is_active": False},
    )
    assert response.status_code == 200, response.text
    profile = await client.get(
        "/auth/v1/users/me", headers=bearer(registered_user["access_token"])
    )
    assert profile.status_code == 401
    login = await client.post(
        "/auth/v1/login", json={"email": "player@example.com", "password": "Player123"}
    )
    assert login.status_code == 403


@pytest.mark.asyncio
async def test_admin_cannot_set_name_without_latin_or_cyrillic_letters(
    client, registered_user, admin_user
):
    """Админское обновление применяет ту же проверку имени, что профиль пользователя."""
    user_id = registered_user["user"]["id"]
    response = await client.patch(
        f"/auth/v1/admin/users/{user_id}",
        headers=bearer(admin_user["access_token"]),
        json={"last_name": "   "},
    )
    assert response.status_code == 422
    profile = await client.get(
        "/auth/v1/users/me", headers=bearer(registered_user["access_token"])
    )
    assert profile.json()["last_name"] == "Игрок"


@pytest.mark.asyncio
async def test_validation_and_not_found_errors_are_http_errors_not_server_errors(client, admin_user):
    """Некорректные параметры и неизвестные id не приводят к 500 ответам."""
    headers = bearer(admin_user["access_token"])
    bad_uuid = await client.patch("/auth/v1/admin/users/not-a-uuid", headers=headers, json={})
    assert bad_uuid.status_code == 422
    missing = await client.patch(
        "/auth/v1/admin/users/00000000-0000-0000-0000-000000000099",
        headers=headers,
        json={"is_active": False},
    )
    assert missing.status_code == 404
    invalid_query = await client.get("/auth/v1/admin/users?limit=0", headers=headers)
    assert invalid_query.status_code == 422
    invalid_events_limit = await client.get(
        "/auth/v1/users/me/events?limit=201", headers=headers
    )
    assert invalid_events_limit.status_code == 422
