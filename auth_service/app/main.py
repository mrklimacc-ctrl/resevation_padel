"""Точка входа auth-сервиса FastAPI."""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from contextlib import asynccontextmanager, suppress

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api.routes import router
from app.bootstrap import bootstrap_admin
from app.config import settings
from app.database import SessionFactory, create_schema, dispose_engine, migrate_telegram_chat_id
from app.logging_config import configure_logging, request_id_var
from app.schemas.auth import UserOut  # noqa: F401 — схема участвует в OpenAPI
from app.security.redis_client import close_redis
from app.services.exceptions import ServiceError
from app.services.registration_outbox import run_registration_outbox

configure_logging("auth-service", settings.log_level)
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Создаёт схему, первого админа и закрывает ресурсы при остановке."""
    logger.info("Запуск auth-service (env=%s)", settings.env)
    await create_schema()
    await migrate_telegram_chat_id()
    async with SessionFactory() as session:
        await bootstrap_admin(session)
    outbox_stop = asyncio.Event()
    outbox_task = (
        asyncio.create_task(run_registration_outbox(outbox_stop))
        if settings.registration_outbox_enabled
        else None
    )
    logger.info(
        "auth-service готов к работе (auth-outbox=%s)",
        "включён" if outbox_task else "выключен",
    )
    try:
        yield
    finally:
        if outbox_task is not None:
            outbox_stop.set()
            outbox_task.cancel()
            with suppress(asyncio.CancelledError):
                await outbox_task
        await close_redis()
        await dispose_engine()
        logger.info("auth-service остановлен")


app = FastAPI(
    title="Padel Club — auth-сервис",
    version="0.1.0",
    description="Регистрация, вход, JWT-сессии, профиль и админка пользователей.",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"] if settings.env == "development" else [],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["X-Request-ID"],
)


@app.middleware("http")
async def request_context_middleware(request: Request, call_next):
    """request_id и замер времени запроса в логах."""
    request_id = request.headers.get("X-Request-ID") or uuid.uuid4().hex
    token = request_id_var.set(request_id)
    started = time.perf_counter()
    try:
        response = await call_next(request)
    except Exception:
        logger.exception("Необработанная ошибка: %s %s", request.method, request.url.path)
        request_id_var.reset(token)
        raise
    duration_ms = (time.perf_counter() - started) * 1000
    response.headers["X-Request-ID"] = request_id
    logger.info(
        "%s %s -> %s (%.1f ms)",
        request.method,
        request.url.path,
        response.status_code,
        duration_ms,
    )
    request_id_var.reset(token)
    return response


@app.exception_handler(ServiceError)
async def service_error_handler(request: Request, exc: ServiceError) -> JSONResponse:
    """Единый формат ошибок бизнес-логики."""
    logger.warning("Бизнес-ошибка %s: %s", exc.code, exc.message)
    return JSONResponse(
        status_code=exc.status_code,
        content={"code": exc.code, "message": exc.message, "details": exc.details},
    )


@app.get("/auth/v1/health", tags=["system"], summary="Проверка живости")
async def health() -> dict:
    """Health-check auth-сервиса."""
    return {"status": "ok", "service": "auth-service", "env": settings.env}


app.include_router(router)
