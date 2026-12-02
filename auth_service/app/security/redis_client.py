"""Синглтон асинхронного Redis-клиента для auth-сервиса."""

from __future__ import annotations

from functools import lru_cache

from redis.asyncio import Redis

from app.config import settings


@lru_cache(maxsize=1)
def get_redis() -> Redis:
    """Возвращает общий Redis-клиент (создаётся лениво)."""
    return Redis.from_url(settings.sessions_redis_url, decode_responses=True)


async def close_redis() -> None:
    """Закрывает соединение Redis при остановке сервиса."""
    client = get_redis()
    await client.aclose()
