"""Точка входа основного сервиса FastAPI."""

from __future__ import annotations

import hashlib
import logging
import time
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response
from sqlalchemy import delete, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.api import admin, bookings, internal, payments, public
from app.bootstrap import bootstrap_demo_data
from app.config import settings
from app.database import SessionFactory, create_schema, dispose_engine
from app.logging_config import configure_logging, request_id_var
from app.models import IdempotencyRecord
from app.repositories.day_openings import DayOpeningsRepository
from app.schemas.common import ErrorOut, HealthOut
from app.security.tokens import decode_access_token
from app.services.day_openings import DayOpeningService
from app.services.exceptions import ServiceError
from app.utils.datetime_utils import now_utc

configure_logging("main-service", settings.log_level)
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Инициализация схемы БД, демо-данных и окна бронирования при старте."""
    logger.info(
        "Запуск main-service: env=%s, tz=%s, horizon=%s дней",
        settings.env,
        settings.club_timezone,
        settings.booking_horizon_days,
    )
    # На этапе разработки схема создаётся напрямую (Alembic не используем).
    await create_schema()
    async with SessionFactory() as session:
        if settings.bootstrap_demo_data:
            await bootstrap_demo_data(session)
        day_service = DayOpeningService(session, DayOpeningsRepository(session))
        await day_service.ensure_window()
        await day_service.open_due()
    logger.info("main-service готов к работе")
    try:
        yield
    finally:
        await dispose_engine()
        logger.info("main-service остановлен")


app = FastAPI(
    title="Padel Club — основной сервис",
    version="0.1.0",
    description="Корты, тайм-слоты, бронирования, админ-панель.",
    lifespan=lifespan,
)

# CORS нужен для отдельного фронтенда (dev: Vite, prod: nginx).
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
    """Добавляет request_id в логи и замеряет длительность запроса."""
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
        extra={"extra_fields": {"status_code": response.status_code, "duration_ms": round(duration_ms, 1)}},
    )
    request_id_var.reset(token)
    return response


_IDEMPOTENT_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
_IDEMPOTENT_PREFIXES = ("/api/v1/bookings", "/api/v1/admin")
_IDEMPOTENCY_STALE_SECONDS = 120


def _replay_idempotent(record: IdempotencyRecord) -> Response:
    """Возвращает сохранённый ответ на повторный запрос с тем же ключом."""
    return Response(
        content=record.response_body or "",
        status_code=record.response_status or 200,
        headers={
            "Content-Type": record.response_content_type or "application/json",
            "Idempotency-Replayed": "true",
        },
    )


async def _drop_idempotency_record(record_id) -> None:
    """Удаляет незавершённую запись, чтобы клиент мог безопасно повторить."""
    try:
        async with SessionFactory() as session:
            await session.execute(delete(IdempotencyRecord).where(IdempotencyRecord.id == record_id))
            await session.commit()
    except Exception:  # noqa: BLE001 — не маскируем исходную ошибку запроса
        logger.exception("Не удалось удалить idempotency-запись %s", record_id)


@app.middleware("http")
async def idempotency_middleware(request: Request, call_next):
    """Повторяет сохранённый ответ для mutating-запросов с Idempotency-Key.

    Ключ генерирует фронтенд, а при его отсутствии — gateway. Записи хранятся
    в PostgreSQL, поэтому защита работает и между разными процессами main.
    """
    path = request.url.path
    key = (request.headers.get("Idempotency-Key") or "").strip()
    if (
        not key
        or request.method not in _IDEMPOTENT_METHODS
        or not any(path.startswith(prefix) for prefix in _IDEMPOTENT_PREFIXES)
    ):
        return await call_next(request)

    authorization = request.headers.get("Authorization") or ""
    parts = authorization.split(maxsplit=1)
    if len(parts) != 2 or parts[0].lower() != "bearer":
        return await call_next(request)
    try:
        principal = decode_access_token(parts[1].strip())
    except Exception:  # noqa: BLE001 — пусть endpoint сам вернёт 401
        return await call_next(request)

    key = key[:255]
    body = await request.body()
    request_hash = hashlib.sha256(
        request.method.encode("utf-8") + b"\n" + path.encode("utf-8") + b"\n" + body
    ).hexdigest()
    now = datetime.now(timezone.utc)
    expires_at = now + timedelta(hours=settings.idempotency_ttl_hours)
    record_id = None

    async with SessionFactory() as session:
        # Недорогая очистка просроченных записей на каждом новом ключе.
        await session.execute(delete(IdempotencyRecord).where(IdempotencyRecord.expires_at < now))
        claim = (
            pg_insert(IdempotencyRecord)
            .values(
                idempotency_key=key,
                user_id=principal.user_id,
                method=request.method,
                path=path,
                request_hash=request_hash,
                status="processing",
                created_at=now,
                updated_at=now,
                expires_at=expires_at,
            )
            .on_conflict_do_nothing(index_elements=["idempotency_key"])
            .returning(IdempotencyRecord.id)
        )
        record_id = (await session.execute(claim)).scalar_one_or_none()
        await session.commit()

    if record_id is None:
        async with SessionFactory() as session:
            record = (
                await session.execute(
                    select(IdempotencyRecord).where(IdempotencyRecord.idempotency_key == key)
                )
            ).scalar_one_or_none()
            if record is None:
                # Крайне редкий случай: запись успели удалить между запросами.
                return await call_next(request)
            if record.request_hash != request_hash:
                return JSONResponse(
                    status_code=409,
                    content={
                        "code": "idempotency_conflict",
                        "message": "Idempotency-Key уже использован для другого запроса",
                        "details": {},
                    },
                )
            if record.status == "completed":
                logger.info("Идемпотентный повтор %s %s", request.method, path)
                return _replay_idempotent(record)

            stale_before = now - timedelta(seconds=_IDEMPOTENCY_STALE_SECONDS)
            if record.updated_at and record.updated_at > stale_before:
                return JSONResponse(
                    status_code=409,
                    content={
                        "code": "idempotency_in_progress",
                        "message": "Запрос с этим ключом уже выполняется",
                        "details": {},
                    },
                )
            reclaimed = (
                await session.execute(
                    update(IdempotencyRecord)
                    .where(
                        IdempotencyRecord.id == record.id,
                        IdempotencyRecord.status == "processing",
                        IdempotencyRecord.updated_at < stale_before,
                    )
                    .values(
                        request_hash=request_hash,
                        updated_at=now,
                        expires_at=expires_at,
                    )
                    .returning(IdempotencyRecord.id)
                )
            ).scalar_one_or_none()
            await session.commit()
            if reclaimed is None:
                return JSONResponse(
                    status_code=409,
                    content={
                        "code": "idempotency_in_progress",
                        "message": "Запрос с этим ключом уже выполняется",
                        "details": {},
                    },
                )
            record_id = reclaimed

    try:
        response = await call_next(request)
    except Exception:
        await _drop_idempotency_record(record_id)
        raise

    if response.status_code >= 500:
        # 5xx обычно означает, что операция не завершилась: разрешаем повтор.
        await _drop_idempotency_record(record_id)
        return response

    if hasattr(response, "body"):
        response_body = response.body
    else:
        chunks: list[bytes] = []
        async for chunk in response.body_iterator:
            chunks.append(chunk)
        response_body = b"".join(chunks)
        response = Response(
            content=response_body,
            status_code=response.status_code,
            headers={
                key: value
                for key, value in response.headers.items()
                if key.lower() not in {"content-length", "transfer-encoding"}
            },
        )

    content_type = response.headers.get("content-type") or "application/json"
    async with SessionFactory() as session:
        await session.execute(
            update(IdempotencyRecord)
            .where(IdempotencyRecord.id == record_id)
            .values(
                status="completed",
                response_status=response.status_code,
                response_body=response_body.decode("utf-8", errors="replace"),
                response_content_type=content_type,
                updated_at=datetime.now(timezone.utc),
            )
        )
        await session.commit()
    return response


@app.exception_handler(ServiceError)
async def service_error_handler(request: Request, exc: ServiceError) -> JSONResponse:
    """Переводит ошибки бизнес-логики в единый JSON-формат."""
    logger.warning(
        "Бизнес-ошибка %s: %s",
        exc.code,
        exc.message,
        extra={"extra_fields": {"error_code": exc.code, "details": exc.details}},
    )
    payload = ErrorOut(code=exc.code, message=exc.message, details=exc.details)
    return JSONResponse(status_code=exc.status_code, content=payload.model_dump(mode="json"))


@app.get("/api/v1/health", response_model=HealthOut, tags=["system"], summary="Проверка живости")
async def health() -> HealthOut:
    """Простой health-check для docker-compose и мониторинга."""
    return HealthOut(
        status="ok",
        service="main-service",
        env=settings.env,
        time=now_utc(),
    )


# Все бизнес-маршруты — под /api/v1. Внутренние живут отдельно и в gateway
# не проксируются.
app.include_router(public.router, prefix="/api/v1")
app.include_router(bookings.router, prefix="/api/v1")
app.include_router(payments.router, prefix="/api/v1")
app.include_router(admin.router, prefix="/api/v1")
app.include_router(internal.router, prefix="/api/v1")
