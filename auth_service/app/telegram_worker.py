"""Отдельный процесс long polling для подтверждения Telegram-регистраций."""

from __future__ import annotations

import asyncio
import logging

from app.database import dispose_engine
from app.services.telegram_registration import run_registration_bot

logger = logging.getLogger("auth.telegram_worker")


async def main() -> None:
    """Запускает polling и освобождает пул БД при остановке контейнера."""
    try:
        await run_registration_bot()
    finally:
        await dispose_engine()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    # HTTPX пишет полный URL Bot API с токеном на уровне INFO; скрываем его.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    asyncio.run(main())
