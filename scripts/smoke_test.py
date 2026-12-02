"""Дымовой сценарий через gateway: регистрация, слоты, холд, бронь, админка.

Запускается внутри docker-сети (нужен httpx из образа main_service):

    docker compose run --rm --no-deps \
        -v "${PWD}/scripts/smoke_test.py:/smoke_test.py:ro" \
        main_service python /smoke_test.py

Скрипт ничего не меняет в коде. При любой ошибке завершается с кодом 1 и
печатает, на каком шаге всё сломалось.
"""

from __future__ import annotations

import os
import sys
import time
import uuid
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import httpx

BASE = os.environ.get("SMOKE_BASE_URL", "http://gateway:8000")
TBILISI = ZoneInfo("Asia/Tbilisi")
client = httpx.Client(base_url=BASE, timeout=20.0)


def step(name: str) -> None:
    """Печатает заголовок шага."""
    print(f"\n=== {name} ===")


def fail(message: str, response: httpx.Response | None = None) -> None:
    """Печатает ошибку и прерывает сценарий."""
    print(f"ОШИБКА: {message}")
    if response is not None:
        print(f"HTTP {response.status_code}: {response.text[:800]}")
    sys.exit(1)


def check(response: httpx.Response, expected: int, name: str) -> dict | list:
    """Проверяет статус ответа и возвращает JSON."""
    if response.status_code != expected:
        fail(f"{name}: ожидали {expected}", response)
    print(f"OK {name}: {response.status_code}")
    return response.json()


def auth(token: str) -> dict[str, str]:
    """Заголовок Authorization."""
    return {"Authorization": f"Bearer {token}"}


def main() -> None:
    """Прогоняет сквозной сценарий."""
    health = check(client.get("/health"), 200, "health gateway")
    print(health)

    courts = check(client.get("/api/v1/courts"), 200, "список кортов")
    if not courts:
        fail("нет активных кортов (демо-данные не созданы?)")
    court = courts[0]
    court_id = court["id"]
    print(f"Корт: {court['name']} ({court_id})")

    tomorrow = (datetime.now(TBILISI) + timedelta(days=1)).date()
    slots = check(
        client.get(f"/api/v1/courts/{court_id}/slots", params={"date": tomorrow.isoformat()}),
        200,
        f"слоты на {tomorrow}",
    )
    if not slots["is_open"]:
        fail(f"день {tomorrow} не открыт для брони")
    free = [s for s in slots["slots"] if s["is_bookable"]]
    if len(free) < 1:
        fail("нет свободных слотов")
    chosen = free[0]
    print(f"Слот: {chosen['slot_start']} цена {chosen['price']} {chosen['currency']}")

    email = f"smoke_{uuid.uuid4().hex[:8]}@example.com"
    password = "SmokePass123"
    tokens = check(
        client.post(
            "/auth/v1/register",
            json={
                "email": email,
                "password": password,
                "first_name": "Смоук",
                "last_name": "Тест",
            },
        ),
        201,
        "регистрация",
    )
    user_token = tokens["access_token"]
    user_id = tokens["user"]["id"]
    print(f"Пользователь: {email} ({user_id})")

    # Публичный эндпоинт с токеном — свой слот должен пометиться is_mine.
    hold = check(
        client.post(
            "/api/v1/bookings/holds",
            headers=auth(user_token),
            json={
                "court_id": court_id,
                "business_date": tomorrow.isoformat(),
                "slots": [chosen["slot_start"]],
                "promo_code": "PADEL10",
            },
        ),
        201,
        "холд с промокодом",
    )
    group_id = hold["group_id"]
    print(f"Группа: {group_id}, итого {hold['total_price']} (скидка {hold['total_discount']})")
    if float(hold["total_discount"]) <= 0:
        fail("промокод PADEL10 не дал скидку")

    # Повторный холд того же слота должен вернуть конфликт (антигонки).
    duplicate = client.post(
        "/api/v1/bookings/holds",
        headers=auth(user_token),
        json={
            "court_id": court_id,
            "business_date": tomorrow.isoformat(),
            "slots": [chosen["slot_start"]],
        },
    )
    if duplicate.status_code != 409:
        fail("повторный холд занятого слота должен вернуть 409", duplicate)
    print("OK антигонки: повторный холд -> 409")

    confirmed = check(
        client.post(f"/api/v1/bookings/holds/{group_id}/confirm", headers=auth(user_token)),
        200,
        "подтверждение брони",
    )
    if confirmed["status"] != "confirmed":
        fail(f"неожиданный статус группы: {confirmed['status']}")

    my = check(client.get("/api/v1/bookings/my", headers=auth(user_token)), 200, "мои брони")
    if my["total"] < 1:
        fail("подтверждённая бронь не попала в кабинет")
    print(f"Мои брони: {my['total']}")

    # Пользователь не должен попадать в админку.
    forbidden = client.get("/api/v1/admin/bookings", headers=auth(user_token))
    if forbidden.status_code != 403:
        fail("обычный пользователь не должен получать админку", forbidden)
    print("OK права: пользователь -> админка 403")

    # Внутренние маршруты не публикуются через gateway.
    internal = client.get("/api/v1/internal/health")
    if internal.status_code != 404:
        fail("internal-маршрут не должен быть доступен через gateway", internal)
    print("OK internal скрыт (404)")

    admin_email = os.environ["BOOTSTRAP_ADMIN_EMAIL"]
    admin_password = os.environ["BOOTSTRAP_ADMIN_PASSWORD"]
    admin_tokens = check(
        client.post(
            "/auth/v1/login",
            json={"email": admin_email, "password": admin_password},
        ),
        200,
        "вход администратора",
    )
    admin_token = admin_tokens["access_token"]
    if admin_tokens["user"]["role"] != "admin":
        fail("bootstrap-пользователь не администратор")

    users = check(
        client.get("/auth/v1/admin/users", headers=auth(admin_token)),
        200,
        "админ: пользователи",
    )
    print(f"Пользователей в системе: {users['total']}")

    admin_bookings = check(
        client.get(
            "/api/v1/admin/bookings",
            headers=auth(admin_token),
            params={"date_value": tomorrow.isoformat()},
        ),
        200,
        "админ: брони за день",
    )
    print(f"Броней за {tomorrow}: {admin_bookings['total']}")

    days = check(client.get("/api/v1/admin/days", headers=auth(admin_token)), 200, "админ: дни")
    print(f"Дней в плане: {len(days['items'])}")

    check(
        client.post("/auth/v1/logout", headers=auth(user_token), json={}),
        200,
        "логаут пользователя",
    )
    revoked = client.get("/api/v1/bookings/my", headers=auth(user_token))
    if revoked.status_code != 401:
        fail("после логаута access-токен должен быть отозван (401)", revoked)
    print("OK логаут: access-токен отозван")

    print("\nДЫМОВОЙ СЦЕНАРИЙ ПРОЙДЕН")


if __name__ == "__main__":
    main()
