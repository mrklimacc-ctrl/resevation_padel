"""Настройка исчерпывающего логирования сервиса.

Все операции пишутся в stdout в структурированном виде: время, уровень,
сервис, request_id, логгер, сообщение. Request-id прокидывается через
contextvar из middleware, поэтому по нему можно собрать всю цепочку
обработки одного HTTP-запроса или фоновой задачи.
"""

from __future__ import annotations

import json
import logging
import sys
from contextvars import ContextVar
from datetime import datetime, timezone
from typing import Any

# Идентификатор текущего запроса/задачи. Значение по умолчанию — "-".
request_id_var: ContextVar[str] = ContextVar("request_id", default="-")
# Идентификатор пользователя (если уже известен) — тоже в логах.
user_id_var: ContextVar[str] = ContextVar("user_id", default="-")


class JsonFormatter(logging.Formatter):
    """Форматирует записи лога в одну JSON-строку (удобно для сбора логов)."""

    def __init__(self, service_name: str) -> None:
        """Запоминает имя сервиса, которое попадёт в каждую запись."""
        super().__init__()
        self.service_name = service_name

    def format(self, record: logging.LogRecord) -> str:
        """Собирает словарь полей и сериализует его в JSON."""
        payload: dict[str, Any] = {
            "ts": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "service": self.service_name,
            "logger": record.name,
            "request_id": request_id_var.get(),
            "user_id": user_id_var.get(),
            "message": record.getMessage(),
        }
        # Произвольные поля, добавленные через logger.info(..., extra={...}).
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        if hasattr(record, "extra_fields") and isinstance(record.extra_fields, dict):
            payload.update(record.extra_fields)
        for key, value in record.__dict__.items():
            if key.startswith("ctx_"):
                payload[key[4:]] = value
        return json.dumps(payload, ensure_ascii=False, default=str)


def configure_logging(service_name: str, level: str = "INFO") -> None:
    """Настраивает корневой логгер сервиса (вызывается один раз при старте).

    Повторный вызов безопасен: обработчики пересоздаются, дубли не появляются.
    """
    root = logging.getLogger()
    root.setLevel(level.upper())
    # Убираем ранее установленные обработчики, чтобы не дублировать строки
    # при импорте модуля в нескольких местах (uvicorn/celery).
    for handler in list(root.handlers):
        root.removeHandler(handler)
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter(service_name))
    root.addHandler(handler)

    # Приглушаем слишком болтливые библиотеки, свои логи остаются полными.
    for noisy in ("uvicorn.access", "sqlalchemy.engine", "aiormq", "httpx"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def log_extra(logger: logging.Logger, level: int, message: str, **fields: Any) -> None:
    """Пишет лог с дополнительными структурированными полями.

    Пример: ``log_extra(log, logging.INFO, "слот забронирован", booking_id=...)``.
    """
    logger.log(level, message, extra={"extra_fields": fields})
