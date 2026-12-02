"""Настройки основного сервиса.

Значения читаются ТОЛЬКО из переменных окружения / файла .env
(требование п. 8 ТЗ: в config.py данные не храним). Класс ``Settings``
реализован как синглтон через ``lru_cache``: при любом импорте
``settings`` мы получаем один и тот же объект конфигурации.
"""

from __future__ import annotations

from datetime import time
from decimal import Decimal
from functools import lru_cache
from zoneinfo import ZoneInfo

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Синглтон-конфигурация основного сервиса."""

    # Разрешаем читать .env (локальный запуск) и переменные окружения
    # (Docker). Лишние переменные игнорируем, чтобы один .env подходил
    # всем сервисам сразу.
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # --- Общее -------------------------------------------------------
    env: str = Field(default="development")
    log_level: str = Field(default="INFO")
    club_timezone: str = Field(default="Asia/Tbilisi")
    club_currency: str = Field(default="GEL")

    # --- PostgreSQL --------------------------------------------------
    # Полный DSN основного сервиса. Обязателен: без БД сервис не имеет смысла.
    main_database_url: str = Field(..., min_length=1)

    # --- Redis -------------------------------------------------------
    redis_host: str = Field(default="redis")
    redis_port: int = Field(default=6379)
    redis_db_sessions: int = Field(default=0)
    redis_db_broker: int = Field(default=1)
    redis_db_cache: int = Field(default=2)
    redis_password: str | None = Field(default=None)

    # --- JWT ---------------------------------------------------------
    jwt_secret: str = Field(..., min_length=16)
    jwt_algorithm: str = Field(default="HS256")
    jwt_issuer: str = Field(default="padel-club")

    # --- Внутренние интеграции --------------------------------------
    service_webhook_secret: str = Field(..., min_length=8)
    notification_service_url: str = Field(default="http://notification_service:8003")

    # --- Бизнес-правила ---------------------------------------------
    slot_duration_minutes: int = Field(default=30, ge=5, le=120)
    business_day_start: time = Field(default=time(8, 0))
    business_day_end: time = Field(default=time(1, 0))
    booking_horizon_days: int = Field(default=30, ge=1, le=365)
    hold_ttl_minutes: int = Field(default=15, ge=1, le=120)
    hold_sweep_interval_seconds: int = Field(default=60, ge=10, le=600)
    # ИЗМЕНЕНО: цена по умолчанию — не 0, а самый дорогой слот 40 GEL
    # (80 GEL/час при 30-минутной сетке), как согласовано с заказчиком.
    default_slot_price: Decimal = Field(default=Decimal("40.00"), ge=0)
    # После трёх нерешённых случаев no_show/no_pay бронирование блокируется.
    booking_block_penalty_threshold: int = Field(default=3, ge=1)
    # Сколько хранить сохранённый ответ идемпотентного запроса.
    idempotency_ttl_hours: int = Field(default=24, ge=1, le=168)
    day_open_random_from: time = Field(default=time(10, 0))
    day_open_random_to: time = Field(default=time(19, 0))
    day_open_plan_lead_days: int = Field(default=31, ge=1, le=365)

    # --- Первичное наполнение ---------------------------------------
    bootstrap_demo_data: bool = Field(default=False)

    @property
    def club_tz(self) -> ZoneInfo:
        """Часовой пояс клуба в виде ZoneInfo."""
        return ZoneInfo(self.club_timezone)

    @property
    def celery_broker_url(self) -> str:
        """DSN брокера Celery (Redis, отдельная логическая БД)."""
        auth = f":{self.redis_password}@" if self.redis_password else ""
        return f"redis://{auth}{self.redis_host}:{self.redis_port}/{self.redis_db_broker}"

    @property
    def celery_result_backend(self) -> str:
        """DSN хранилища результатов Celery."""
        auth = f":{self.redis_password}@" if self.redis_password else ""
        return f"redis://{auth}{self.redis_host}:{self.redis_port}/{self.redis_db_cache}"

    @property
    def sessions_redis_url(self) -> str:
        """DSN Redis для сессий/кэша (используется не основным сервисом,
        а auth-сервисом и gateway; оставлен здесь для единообразия)."""
        auth = f":{self.redis_password}@" if self.redis_password else ""
        return f"redis://{auth}{self.redis_host}:{self.redis_port}/{self.redis_db_sessions}"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Возвращает синглтон настроек (кэшируется на процесс)."""
    return Settings()


# Единая точка доступа к настройкам внутри сервиса.
settings = get_settings()
