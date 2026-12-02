"""Redis-хранилище активных JWT-сессий (whitelist).

Access-токен живёт 30 минут, refresh — 7 дней. Оба кладутся в Redis:
* ``auth:access:{jti}``  → user_id (TTL access);
* ``auth:refresh:{jti}`` → user_id (TTL refresh);
* ``auth:user:access:{user_id}`` / ``auth:user:refresh:{user_id}`` — наборы
  jti для «выхода со всех устройств».

Gateway проверяет наличие access-jti в Redis, поэтому логаут реально
отзывает токен, а не только удаляет его на клиенте.
"""

from __future__ import annotations

import uuid

from redis.asyncio import Redis

from app.config import settings
from app.security.tokens import TokenPair


class SessionStore:
    """Обёртка над Redis для сессий."""

    def __init__(self, redis: Redis) -> None:
        """Принимает асинхронный Redis-клиент."""
        self.redis = redis

    @staticmethod
    def _access_key(jti: str) -> str:
        """Ключ access-токена."""
        return f"auth:access:{jti}"

    @staticmethod
    def _refresh_key(jti: str) -> str:
        """Ключ refresh-токена."""
        return f"auth:refresh:{jti}"

    @staticmethod
    def _user_access_key(user_id: str) -> str:
        """Набор access-jti пользователя."""
        return f"auth:user:access:{user_id}"

    @staticmethod
    def _user_refresh_key(user_id: str) -> str:
        """Набор refresh-jti пользователя."""
        return f"auth:user:refresh:{user_id}"

    async def save_pair(self, user_id: uuid.UUID, pair: TokenPair) -> None:
        """Сохраняет оба jti в whitelist и в пользовательские наборы."""
        uid = str(user_id)
        async with self.redis.pipeline(transaction=True) as pipe:
            pipe.set(self._access_key(pair.access_jti), uid, ex=settings.access_ttl_seconds)
            pipe.set(self._refresh_key(pair.refresh_jti), uid, ex=settings.refresh_ttl_seconds)
            pipe.sadd(self._user_access_key(uid), pair.access_jti)
            pipe.expire(self._user_access_key(uid), settings.refresh_ttl_seconds)
            pipe.sadd(self._user_refresh_key(uid), pair.refresh_jti)
            pipe.expire(self._user_refresh_key(uid), settings.refresh_ttl_seconds)
            await pipe.execute()

    async def is_access_active(self, jti: str) -> bool:
        """Проверяет, что access-токен не отозван."""
        return await self.redis.exists(self._access_key(jti)) == 1

    async def is_refresh_active(self, jti: str) -> bool:
        """Проверяет, что refresh-токен не отозван/не ротирован."""
        return await self.redis.exists(self._refresh_key(jti)) == 1

    async def consume_refresh(self, jti: str) -> str | None:
        """Атомарно «изымает» refresh-токен (защита от двойной ротации).

        Возвращает user_id, если токен был активен, иначе None.
        """
        key = self._refresh_key(jti)
        user_id = await self.redis.getdel(key)
        if user_id:
            await self.redis.srem(self._user_refresh_key(user_id), jti)
        return user_id

    async def revoke_access(self, user_id: uuid.UUID, jti: str) -> None:
        """Отзывает access-токен."""
        uid = str(user_id)
        await self.redis.delete(self._access_key(jti))
        await self.redis.srem(self._user_access_key(uid), jti)

    async def revoke_refresh(self, user_id: uuid.UUID, jti: str) -> None:
        """Отзывает refresh-токен."""
        uid = str(user_id)
        await self.redis.delete(self._refresh_key(jti))
        await self.redis.srem(self._user_refresh_key(uid), jti)

    async def revoke_all(self, user_id: uuid.UUID) -> None:
        """Отзывает все токены пользователя (выход со всех устройств)."""
        uid = str(user_id)
        access_key = self._user_access_key(uid)
        refresh_key = self._user_refresh_key(uid)
        access_jtis = await self.redis.smembers(access_key)
        refresh_jtis = await self.redis.smembers(refresh_key)
        async with self.redis.pipeline(transaction=True) as pipe:
            for jti in access_jtis:
                pipe.delete(self._access_key(jti))
            for jti in refresh_jtis:
                pipe.delete(self._refresh_key(jti))
            pipe.delete(access_key)
            pipe.delete(refresh_key)
            await pipe.execute()
