"""Настройки auth-сервиса (синглтон, значения только из окружения)."""

from __future__ import annotations

from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Конфигурация auth-сервиса."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    env: str = Field(default="development")
    log_level: str = Field(default="INFO")

    # Своя БД auth-сервиса.
    auth_database_url: str = Field(..., min_length=1)

    # Redis-сессии (whitelist JWT).
    redis_host: str = Field(default="redis")
    redis_port: int = Field(default=6379)
    redis_db_sessions: int = Field(default=0)
    redis_password: str | None = Field(default=None)

    # JWT.
    jwt_secret: str = Field(..., min_length=16)
    jwt_algorithm: str = Field(default="HS256")
    jwt_issuer: str = Field(default="padel-club")
    access_token_ttl_minutes: int = Field(default=30, ge=1, le=1440)
    refresh_token_ttl_days: int = Field(default=7, ge=1, le=365)

    # Первичный администратор (создаётся при старте, если задан).
    bootstrap_admin_email: str | None = Field(default=None)
    bootstrap_admin_password: str | None = Field(default=None)
    bootstrap_admin_first_name: str = Field(default="Club")
    bootstrap_admin_last_name: str = Field(default="Admin")

    # Токен общий с notification-service; auth-service использует long polling
    # только для завершения одноразовой регистрации.
    telegram_bot_notification_api_key: str | None = Field(default=None, min_length=1)
    telegram_bot_username: str = Field(default="PadelCentreNotificationBot")

    # ИЗМЕНЕНО: outbox регистрации в auth-БД. Событие пишется вместе с
    # пользователем, а фоновый dispatcher отправляет его в notification-service.
    notification_service_url: str = Field(default="http://notification_service:8003")
    service_webhook_secret: str = Field(default="dev-webhook-secret-9a2e5c7b", min_length=8)
    registration_outbox_enabled: bool = Field(default=True)
    outbox_dispatch_interval_seconds: int = Field(default=10, ge=1, le=300)

    @property
    def sessions_redis_url(self) -> str:
        """DSN Redis для сессий."""
        auth = f":{self.redis_password}@" if self.redis_password else ""
        return f"redis://{auth}{self.redis_host}:{self.redis_port}/{self.redis_db_sessions}"

    @property
    def access_ttl_seconds(self) -> int:
        """TTL access-токена в секундах."""
        return self.access_token_ttl_minutes * 60

    @property
    def refresh_ttl_seconds(self) -> int:
        """TTL refresh-токена в секундах."""
        return self.refresh_token_ttl_days * 24 * 3600


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Синглтон настроек."""
    return Settings()


settings = get_settings()
