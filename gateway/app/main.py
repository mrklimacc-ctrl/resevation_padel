"""Gateway: единая точка входа, проверка JWT/прав и проксирование.

Правила:
* публичные маршруты (корты, слоты, регистрация/вход) доступны без токена;
* остальные требуют валидный access-токен из Redis-whitelist;
* /api/v1/admin/* и /auth/v1/admin/* — только роль admin;
* /api/v1/internal/* не публикуются наружу вообще (service-to-service).
"""

from __future__ import annotations

import logging
import re
import time
import uuid
from contextlib import asynccontextmanager
from typing import Iterable

import httpx
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response
from redis.asyncio import Redis

from app.config import settings
from app.security import TokenError, UserContext, decode_access_token

LOG_LEVEL = settings.log_level.upper()
logging.basicConfig(
    level=LOG_LEVEL,
    format='{"ts":"%(asctime)s","level":"%(levelname)s","service":"gateway",'
    '"logger":"%(name)s","message":"%(message)s"}',
)
logger = logging.getLogger("gateway")

# Точные публичные маршруты (метод + регулярное выражение пути).
_PUBLIC_GET = (
    re.compile(r"^/api/v1/health$"),
    re.compile(r"^/api/v1/courts$"),
    re.compile(r"^/api/v1/courts/[0-9a-fA-F-]{36}$"),
    re.compile(r"^/api/v1/courts/[0-9a-fA-F-]{36}/slots$"),
    re.compile(r"^/api/v1/availability$"),
    re.compile(r"^/auth/v1/health$"),
    re.compile(r"^/health$"),
)
_PUBLIC_POST = (
    re.compile(r"^/auth/v1/register$"),
    # ИЗМЕНЕНО: Telegram-регистрация начинается и проверяется до выдачи JWT.
    re.compile(r"^/auth/v1/register/telegram/start$"),
    re.compile(r"^/auth/v1/register/telegram/status$"),
    re.compile(r"^/auth/v1/login$"),
    re.compile(r"^/auth/v1/refresh$"),
)

# Карта «префикс → адрес сервиса». Внутренние пути не маршрутизируются.
_SERVICE_MAP = (
    ("/auth/", settings.auth_service_url),
    ("/api/", settings.main_service_url),
    ("/payments/", settings.payment_service_url),
)

# Заголовки, которые нельзя пересылать как есть.
_HOP_BY_HOP = {
    "connection",
    "keep-alive",
    "proxy-authenticate",
    "proxy-authorization",
    "te",
    "trailers",
    "transfer-encoding",
    "upgrade",
    "host",
    "content-length",
    "accept-encoding",
}


def _is_public(method: str, path: str) -> bool:
    """Проверяет, разрешён ли маршрут без токена."""
    if method == "GET":
        return any(pattern.match(path) for pattern in _PUBLIC_GET)
    if method == "POST":
        return any(pattern.match(path) for pattern in _PUBLIC_POST)
    return False


def _is_admin_path(path: str) -> bool:
    """Проверяет, что путь относится к админке."""
    return path.startswith("/api/v1/admin") or path.startswith("/auth/v1/admin")


def _extract_token(request: Request) -> str | None:
    """Bearer-токен из заголовка Authorization."""
    header = request.headers.get("Authorization")
    if not header:
        return None
    parts = header.split(maxsplit=1)
    if len(parts) != 2 or parts[0].lower() != "bearer":
        return None
    return parts[1].strip() or None


def _upstream_for(path: str) -> str | None:
    """Определяет адрес сервиса по префиксу."""
    for prefix, base in _SERVICE_MAP:
        if path.startswith(prefix):
            return base
    return None


def _filter_response_headers(headers: Iterable[tuple[str, str]]) -> dict[str, str]:
    """Убирает hop-by-hop заголовки из ответа upstream."""
    return {
        key: value
        for key, value in headers
        if key.lower() not in {"content-encoding", "content-length", "transfer-encoding", "connection"}
    }


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Создаёт общие клиенты Redis/httpx на время жизни приложения."""
    logger.info(
        "Запуск gateway: auth=%s main=%s payments=%s",
        settings.auth_service_url,
        settings.main_service_url,
        settings.payment_service_url,
    )
    app.state.redis = Redis.from_url(settings.sessions_redis_url, decode_responses=True)
    # Таймаут чуть больше типичного запроса к БД, но без «вечного» ожидания.
    app.state.http = httpx.AsyncClient(timeout=httpx.Timeout(30.0, connect=5.0))
    try:
        yield
    finally:
        await app.state.http.aclose()
        await app.state.redis.aclose()
        logger.info("Gateway остановлен")


app = FastAPI(title="Padel Club — gateway", version="0.1.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"] if settings.env == "development" else [],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["X-Request-ID", "Idempotency-Replayed"],
)


@app.get("/health", tags=["system"], summary="Проверка живости gateway")
async def health() -> dict:
    """Health-check самого gateway."""
    return {"status": "ok", "service": "gateway", "env": settings.env}


@app.api_route(
    "/{path:path}",
    methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD"],
)
async def proxy(request: Request, path: str):
    """Единая точка маршрутизации запросов к внутренним сервисам."""
    started = time.perf_counter()
    request_id = request.headers.get("X-Request-ID") or uuid.uuid4().hex
    full_path = request.url.path

    # Внутренние эндпоинты принципиально не публикуем через gateway.
    if full_path.startswith("/api/v1/internal"):
        return JSONResponse(
            status_code=404,
            content={"code": "not_found", "message": "Маршрут не найден", "details": {}},
        )

    base_url = _upstream_for(full_path)
    if base_url is None:
        return JSONResponse(
            status_code=404,
            content={"code": "not_found", "message": "Маршрут не найден", "details": {}},
        )

    # --- Проверка токена и прав -------------------------------------
    user: UserContext | None = None
    token = _extract_token(request)
    if token:
        try:
            user = decode_access_token(token)
            # Whitelist в Redis: логаут реально отзывает access-токен.
            if await request.app.state.redis.exists(f"auth:access:{user.jti}") != 1:
                user = None
        except TokenError:
            user = None

    if not _is_public(request.method, full_path):
        if user is None:
            return JSONResponse(
                status_code=401,
                content={
                    "code": "unauthorized",
                    "message": "Требуется авторизация",
                    "details": {},
                },
            )
        if _is_admin_path(full_path) and not user.is_admin:
            return JSONResponse(
                status_code=403,
                content={
                    "code": "forbidden",
                    "message": "Требуются права администратора",
                    "details": {},
                },
            )

    # --- Проксирование ----------------------------------------------
    headers = {
        key: value
        for key, value in request.headers.items()
        if key.lower() not in _HOP_BY_HOP
    }
    headers["X-Request-ID"] = request_id
    # ИЗМЕНЕНО: если фронтенд не прислал ключ идемпотентности, gateway
    # генерирует его сам для любого mutating-запроса. Повтор сетевого запроса
    # с тем же ключом не выполнит бронирование/отмену второй раз.
    if request.method in {"POST", "PUT", "PATCH", "DELETE"} and not any(
        header.lower() == "idempotency-key" for header in headers
    ):
        headers["Idempotency-Key"] = str(uuid.uuid4())
    if user is not None:
        # В HTTP-заголовки можно класть только ASCII, а имя/почта могут быть
        # на кириллице. Сервисы и так декодируют JWT и берут профиль оттуда,
        # поэтому пробрасываем лишь безопасные идентификаторы для трассировки.
        headers["X-User-Id"] = user.user_id
        headers["X-User-Role"] = user.role

    body = await request.body()
    upstream_url = f"{base_url.rstrip('/')}{full_path}"
    try:
        upstream = await request.app.state.http.request(
            request.method,
            upstream_url,
            params=request.query_params,
            content=body,
            headers=headers,
        )
    except httpx.RequestError as exc:
        logger.error("Ошибка проксирования %s %s: %s", request.method, full_path, exc)
        return JSONResponse(
            status_code=502,
            content={
                "code": "upstream_unavailable",
                "message": "Сервис временно недоступен",
                "details": {},
            },
        )

    response = Response(
        content=upstream.content,
        status_code=upstream.status_code,
        headers=_filter_response_headers(upstream.headers.items()),
    )
    response.headers["X-Request-ID"] = request_id
    logger.info(
        "%s %s -> %s (%.1f ms, user=%s)",
        request.method,
        full_path,
        upstream.status_code,
        (time.perf_counter() - started) * 1000,
        user.user_id if user else "anonymous",
    )
    return response
