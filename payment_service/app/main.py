"""Заглушка payment-сервиса.

Эмулирует провайдера оплаты: принимает внутренний payment_id, генерирует
внешний id и присылает в main-сервис подписанный вебхук об успехе/неудаче.
Реальный провайдер заменит только реализацию `/simulate`, контракт вебхука
сохранится.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import uuid
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from app.config import settings

logging.basicConfig(
    level=settings.log_level.upper(),
    format='{"ts":"%(asctime)s","level":"%(levelname)s","service":"payment-service",'
    '"message":"%(message)s"}',
)
logger = logging.getLogger("payment")


def _sign(body: bytes) -> str:
    """HMAC-SHA256 подпись тела вебхука."""
    return hmac.new(
        settings.service_webhook_secret.encode("utf-8"), body, hashlib.sha256
    ).hexdigest()


class SimulatePaymentRequest(BaseModel):
    """Параметры эмуляции оплаты."""

    payment_id: str = Field(min_length=10)
    amount: str = Field(min_length=1)
    currency: str = "GEL"
    result: str = Field(default="success", pattern="^(success|failure)$")


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Создаёт HTTP-клиент для вебхука."""
    app.state.http = httpx.AsyncClient(timeout=15.0)
    try:
        yield
    finally:
        await app.state.http.aclose()


app = FastAPI(title="Padel Club — payment stub", version="0.1.0", lifespan=lifespan)


@app.get("/payments/v1/health", tags=["system"], summary="Health-check")
async def health() -> dict:
    """Проверка живости."""
    return {"status": "ok", "service": "payment-service", "env": settings.env}


@app.post("/payments/v1/simulate", summary="Эмулировать оплату")
async def simulate(payload: SimulatePaymentRequest, request: Request) -> JSONResponse:
    """Отправляет в main-сервис результат «оплаты» по намерению."""
    external_id = f"stub-{uuid.uuid4().hex}"
    status = "succeeded" if payload.result == "success" else "failed"
    body = json.dumps(
        {
            "payment_id": payload.payment_id,
            "external_id": external_id,
            "status": status,
            "amount": payload.amount,
            "currency": payload.currency,
        },
        separators=(",", ":"),
    ).encode("utf-8")

    url = f"{settings.main_service_url.rstrip('/')}/api/v1/internal/payments/webhook"
    try:
        response = await request.app.state.http.post(
            url,
            content=body,
            headers={
                "Content-Type": "application/json",
                "X-Signature": _sign(body),
            },
        )
        response.raise_for_status()
    except Exception as exc:  # noqa: BLE001
        logger.error("Не удалось передать результат оплаты: %s", exc)
        return JSONResponse(
            status_code=502,
            content={"code": "webhook_failed", "message": str(exc)},
        )

    logger.info("Эмуляция оплаты payment_id=%s status=%s", payload.payment_id, status)
    return JSONResponse(
        status_code=200,
        content={
            "ok": True,
            "payment_id": payload.payment_id,
            "external_id": external_id,
            "status": status,
        },
    )
