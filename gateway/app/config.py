"""Настройки gateway (синглтон, значения только из окружения)."""

from __future__ import annotations

from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Конфигурация gateway."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    env: str = Field(default="development")
    log_level: str = Field(default="INFO")

    auth_service_url: str = Field(default="http://auth_service:8001")
    main_service_url: str = Field(default="http://main_service:8002")
    payment_service_url: str = Field(default="http://payment_service:8004")

    redis_host: str = Field(default="redis")
    redis_port: int = Field(default=6379)
    redis_db_sessions: int = Field(default=0)
    redis_password: str | None = Field(default=None)

    jwt_secret: str = Field(..., min_length=16)
    jwt_algorithm: str = Field(default="HS256")
    jwt_issuer: str = Field(default="padel-club")

    @property
    def sessions_redis_url(self) -> str:
        """DSN Redis с access-токенами."""
        auth = f":{self.redis_password}@" if self.redis_password else ""
        return f"redis://{auth}{self.redis_host}:{self.redis_port}/{self.redis_db_sessions}"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Синглтон настроек gateway."""
    return Settings()


settings = get_settings()
