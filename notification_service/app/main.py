"""HTTP API notification-service для email и Telegram-доставки."""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone

import httpx
from fastapi import FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import select, text

from app.config import settings
from app.database import SessionFactory, create_schema, dispose_engine
from app.models import NotificationDelivery, NotificationRecipient
from app.schemas import (
    NotificationCopyListOut,
    NotificationCopyOut,
    NotificationCopyUpdate,
)
from app.services.copies import NotificationCopyService
from app.services.delivery import BOOKING_EVENTS, dispatch_event

logging.basicConfig(
    level=settings.log_level.upper(),
    format='{"ts":"%(asctime)s","level":"%(levelname)s","service":"notification-service",'
    '"message":"%(message)s"}',
)
# Запросы Telegram содержат bot token в URL, поэтому HTTP-клиент не логирует INFO.
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)
logger = logging.getLogger("notification")

_MAX_ERROR = 1000
_MAX_MAIN_ATTEMPTS = 5


class RecipientUpdate(BaseModel):
    """Запрос администратора на включение или отключение канала."""

    is_disabled: bool
    reason: str | None = Field(default=None, max_length=1000)


def _sign(body: bytes) -> str:
    """Подписывает межсервисный запрос HMAC-SHA256."""
    return hmac.new(
        settings.service_webhook_secret.encode("utf-8"), body, hashlib.sha256
    ).hexdigest()


def _verify(body: bytes, signature: str | None) -> bool:
    """Проверяет подпись webhook без сравнения строк по времени."""
    return bool(signature) and hmac.compare_digest(_sign(body), signature or "")


def _admin_authorized(provided: str | None) -> bool:
    """Проверяет ключ локального admin API."""
    return bool(provided) and hmac.compare_digest(
        settings.service_webhook_secret, provided or ""
    )


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Подготавливает базу и HTTP-клиент на время работы сервиса."""
    await create_schema()
    # ИЗМЕНЕНО: администраторская Telegram-копия больше не отправляется,
    # поэтому проверять TELEGRAM_ADMIN_CHAT_ID при старте не нужно.
    app.state.http = httpx.AsyncClient(timeout=httpx.Timeout(15.0, connect=5.0))
    try:
        yield
    finally:
        await app.state.http.aclose()
        await dispose_engine()


app = FastAPI(title="Padel Club — notification-service", version="0.2.0", lifespan=lifespan)


@app.get("/notifications/v1/health", tags=["system"], summary="Health-check")
async def health() -> dict:
    """Проверяет доступность базы и готовность каналов."""
    async with SessionFactory() as session:
        await session.execute(text("SELECT 1"))
    return {
        "status": "ok",
        "service": "notification-service",
        "env": settings.env,
        "email_configured": bool(settings.smtp_host),
        "telegram_configured": bool(settings.telegram_bot_notification_api_key),
        # ИЗМЕНЕНО: admin-копии теперь хранятся в notification_copies,
        # отдельный telegram_admin_configured больше не нужен.
        "copies_archive": True,
    }


@app.get(
    "/notifications/v1/admin/copies",
    response_model=NotificationCopyListOut,
    summary="Архив копий уведомлений",
)
async def list_notification_copies(
    x_admin_key: str | None = Header(default=None, alias="X-Admin-Key"),
    is_read: bool | None = Query(default=None),
    event_type: str | None = Query(default=None, max_length=50),
    kind: str | None = Query(default=None, max_length=30),
    limit: int = Query(default=50, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> NotificationCopyListOut:
    """Возвращает копии уведомлений и служебные ошибки доставки."""
    if not _admin_authorized(x_admin_key):
        raise HTTPException(status_code=401, detail="Требуется ключ администратора")
    rows, total, unread = await NotificationCopyService().list_copies(
        limit=limit,
        offset=offset,
        is_read=is_read,
        event_type=event_type,
        kind=kind,
    )
    return NotificationCopyListOut(
        items=[NotificationCopyOut.model_validate(row) for row in rows],
        total=total,
        unread=unread,
        limit=limit,
        offset=offset,
    )


@app.get(
    "/notifications/v1/admin/copies/{copy_id}",
    response_model=NotificationCopyOut,
    summary="Копия уведомления по id",
)
async def get_notification_copy(
    copy_id: uuid.UUID,
    x_admin_key: str | None = Header(default=None, alias="X-Admin-Key"),
) -> NotificationCopyOut:
    """Возвращает полный текст одной копии."""
    if not _admin_authorized(x_admin_key):
        raise HTTPException(status_code=401, detail="Требуется ключ администратора")
    try:
        row = await NotificationCopyService().get_copy(copy_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return NotificationCopyOut.model_validate(row)


@app.patch(
    "/notifications/v1/admin/copies/{copy_id}",
    response_model=NotificationCopyOut,
    summary="Отметить копию прочитанной",
)
async def update_notification_copy(
    copy_id: uuid.UUID,
    payload: NotificationCopyUpdate,
    x_admin_key: str | None = Header(default=None, alias="X-Admin-Key"),
) -> NotificationCopyOut:
    """Меняет признак прочтения копии."""
    if not _admin_authorized(x_admin_key):
        raise HTTPException(status_code=401, detail="Требуется ключ администратора")
    try:
        row = await NotificationCopyService().set_read(copy_id, payload.is_read)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return NotificationCopyOut.model_validate(row)


@app.post("/notifications/v1/dispatch", status_code=202, summary="Принять outbox-событие")
async def dispatch(
    request: Request,
    x_signature: str | None = Header(default=None, alias="X-Signature"),
) -> JSONResponse:
    """Дедуплицирует событие, доставляет каналы и сообщает результат в main."""
    body = await request.body()
    if not _verify(body, x_signature):
        return JSONResponse(status_code=401, content={"code": "unauthorized", "message": "Неверная подпись"})
    try:
        event = json.loads(body)
    except (json.JSONDecodeError, UnicodeDecodeError):
        return JSONResponse(status_code=400, content={"code": "bad_request", "message": "Некорректный JSON"})
    if not isinstance(event, dict) or not event.get("event_id") or not isinstance(event.get("payload"), dict):
        return JSONResponse(status_code=400, content={"code": "bad_request", "message": "Некорректное событие"})
    if event.get("event_type") not in BOOKING_EVENTS:
        return JSONResponse(status_code=400, content={"code": "unsupported_event", "message": "Неподдерживаемый тип события"})

    try:
        result = await dispatch_event(event, request.app.state.http)
    except ValueError as exc:
        return JSONResponse(status_code=400, content={"code": "bad_request", "message": str(exc)[:_MAX_ERROR]})
    except Exception as exc:  # noqa: BLE001 — main повторит при ошибке инфраструктуры
        logger.exception("Ошибка обработки event_id=%s", event.get("event_id"))
        return JSONResponse(
            status_code=502,
            content={"code": "dispatch_failed", "message": f"{type(exc).__name__}: {exc}"[:_MAX_ERROR]},
        )

    # ИЗМЕНЕНО: auth-события (регистрация) не имеют записи в outbox main,
    # поэтому callback в main для них не отправляем — иначе auth-outbox
    # бесконечно повторял бы событие из-за 404.
    if event.get("event_type") != "user_registered":
        callback_body = json.dumps(
            {
                "event_id": str(event["event_id"]),
                "delivery_status": "delivered" if result["complete"] else "failed",
                "error": "; ".join(result["errors"])[:_MAX_ERROR] if result["errors"] else None,
            },
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode("utf-8")
        callback_url = (
            f"{settings.main_service_url.rstrip('/')}/api/v1/internal/notifications/callback"
        )
        try:
            response = await request.app.state.http.post(
                callback_url,
                content=callback_body,
                headers={"Content-Type": "application/json", "X-Signature": _sign(callback_body)},
            )
            response.raise_for_status()
        except Exception as exc:  # noqa: BLE001 — durable delivery rows make callback retries safe
            logger.error("Callback main не прошёл event_id=%s: %s", event.get("event_id"), exc)
            return JSONResponse(
                status_code=502,
                content={"code": "callback_failed", "message": str(exc)[:_MAX_ERROR]},
            )

    # Временные ошибки возвращают 502 для повтора outbox. Постоянный отказ или
    # исчерпание пяти попыток остаются в панели ошибок для ручной обработки.
    if result["failed"] and int(event.get("attempt") or 1) < _MAX_MAIN_ATTEMPTS:
        return JSONResponse(
            status_code=502,
            content={"code": "delivery_retry", "event_id": event["event_id"], **result},
        )
    return JSONResponse(status_code=202, content={"ok": True, "event_id": event["event_id"], **result})


@app.get("/notifications/v1/admin/deliveries", summary="Ошибки и состояние доставки")
async def list_deliveries(
    x_admin_key: str | None = Header(default=None, alias="X-Admin-Key"),
    status: str | None = Query(default=None, max_length=30),
    limit: int = Query(default=100, ge=1, le=500),
) -> dict:
    """Возвращает историю доставок для ручного разбора администратором."""
    if not _admin_authorized(x_admin_key):
        raise HTTPException(status_code=401, detail="Требуется ключ администратора")
    async with SessionFactory() as session:
        statement = select(NotificationDelivery).order_by(NotificationDelivery.created_at.desc()).limit(limit)
        if status:
            statement = statement.where(NotificationDelivery.status == status)
        rows = (await session.execute(statement)).scalars().all()
        disabled = (
            await session.execute(
                select(NotificationRecipient)
                .where(NotificationRecipient.is_disabled.is_(True))
                .order_by(NotificationRecipient.updated_at.desc())
                .limit(limit)
            )
        ).scalars().all()
    return {
        "items": [
            {
                "id": str(row.id),
                "event_id": row.event_id,
                "event_type": row.event_type,
                "channel": row.channel,
                "recipient": row.recipient,
                "status": row.status,
                "attempts": row.attempts,
                "is_permanent": row.is_permanent,
                "last_error": row.last_error,
                "created_at": row.created_at,
                "updated_at": row.updated_at,
                "delivered_at": row.delivered_at,
            }
            for row in rows
        ],
        "disabled_recipients": [
            {
                "id": str(row.id),
                "channel": row.channel,
                "recipient": row.recipient,
                "reason": row.disable_reason,
                "updated_at": row.updated_at,
            }
            for row in disabled
        ],
    }


@app.patch("/notifications/v1/admin/recipients/{recipient_id}", summary="Изменить состояние канала")
async def update_recipient(
    recipient_id: str,
    payload: RecipientUpdate,
    x_admin_key: str | None = Header(default=None, alias="X-Admin-Key"),
) -> dict:
    """Позволяет админу вручную включить/отключить проблемный адрес."""
    if not _admin_authorized(x_admin_key):
        raise HTTPException(status_code=401, detail="Требуется ключ администратора")
    async with SessionFactory() as session:
        try:
            row_id = uuid.UUID(recipient_id)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail="Некорректный recipient_id") from exc
        row = await session.get(NotificationRecipient, row_id)
        if row is None:
            raise HTTPException(status_code=404, detail="Получатель не найден")
        row.is_disabled = payload.is_disabled
        row.disable_reason = payload.reason if payload.is_disabled else None
        row.updated_at = datetime.now(timezone.utc)
        await session.commit()
    return {"ok": True, "id": recipient_id, "is_disabled": payload.is_disabled}
