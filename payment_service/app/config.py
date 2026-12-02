"""Настройки payment-сервиса-заглушки."""

from __future__ import annotations

from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Конфигурация заглушки оплаты."""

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


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Синглтон настроек."""
    return Settings()


settings = get_settings()
