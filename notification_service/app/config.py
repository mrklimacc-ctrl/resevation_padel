"""Настройки notification-сервиса."""

from __future__ import annotations

from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Конфигурация сервиса уведомлений."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    env: str = Field(default="development")
    log_level: str = Field(default="INFO")
    service_webhook_secret: str = Field(..., min_length=8)
    main_service_url: str = Field(default="http://main_service:8002")
    notification_database_url: str = Field(..., min_length=1)

    # В разработке почту принимает Mailpit; реальные SMTP-реквизиты не нужны.
    smtp_host: str = Field(default="mailpit")
    smtp_port: int = Field(default=1025, ge=1, le=65535)
    smtp_username: str | None = Field(default=None)
    smtp_password: str | None = Field(default=None)
    smtp_starttls: bool = Field(default=False)
    smtp_ssl: bool = Field(default=False)
    email_from: str = Field(default="training_centre@padel.org")
    email_from_name: str = Field(default="Padel Centre")
    admin_email: str = Field(default="klimacc@bk.ru")

    telegram_bot_notification_api_key: str | None = Field(default=None, min_length=1)
    # Для личного чата Bot API принимает числовой chat_id, не @username.
    telegram_admin_chat_id: str | None = Field(default=None)
    telegram_api_base_url: str = Field(default="https://api.telegram.org")


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Синглтон настроек."""
    return Settings()


settings = get_settings()
