"""Общие фикстуры интеграционных тестов auth API."""

from __future__ import annotations

import pytest_asyncio
from asgi_lifespan import LifespanManager
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text

from app.database import Base, SessionFactory, engine
from app.main import app
from app.security.redis_client import get_redis


@pytest_asyncio.fixture(scope="session", autouse=True)
async def database_schema():
    """Создаёт и удаляет схему auth в выделенной тестовой БД."""
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.drop_all)
        await connection.run_sync(Base.metadata.create_all)
    yield
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.drop_all)
    await engine.dispose()


@pytest_asyncio.fixture(scope="session", autouse=True)
async def app_lifespan(database_schema):
    """Запускает приложение как ASGI-сервис и закрывает его ресурсы."""
    async with LifespanManager(app):
        yield


@pytest_asyncio.fixture(autouse=True)
async def clean_state(app_lifespan):
    """Изолирует тесты очисткой таблиц и Redis-сессий."""
    redis = get_redis()
    await redis.flushdb()
    async with engine.begin() as connection:
        await connection.execute(
            text(
                'TRUNCATE "auth_events", "pending_telegram_registrations", '
                '"notification_outbox", "users" CASCADE'
            )
        )
    yield


@pytest_asyncio.fixture
async def client(clean_state):
    """Предоставляет HTTP-клиент без сетевого порта к реальному ASGI app."""
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://auth.test") as api:
        yield api


@pytest_asyncio.fixture
async def registered_user(client):
    """Создаёт стандартного пользователя через публичный HTTP endpoint."""
    response = await client.post(
        "/auth/v1/register",
        json={
            "email": "player@example.com",
            "password": "Player123",
            "first_name": "Тест",
            "last_name": "Игрок",
            "telegram_username": "@player_test",
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


@pytest_asyncio.fixture
async def admin_user(client):
    """Создаёт администратора через публичный bootstrap-контракт окружения."""
    async with SessionFactory() as session:
        from app.models import User, UserRole
        from app.security.passwords import hash_password

        admin = User(
            email="admin@example.com",
            first_name="Club",
            last_name="Admin",
            password_hash=hash_password("AdminPass123"),
            role=UserRole.ADMIN,
            is_active=True,
        )
        session.add(admin)
        await session.commit()
    response = await client.post(
        "/auth/v1/login", json={"email": "admin@example.com", "password": "AdminPass123"}
    )
    assert response.status_code == 200, response.text
    return response.json()
