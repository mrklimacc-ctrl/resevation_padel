"""Подпись и проверка service-to-service вебхуков (HMAC-SHA256)."""

from __future__ import annotations

import hashlib
import hmac

from app.config import settings
from app.services.exceptions import BadRequestError


def sign_payload(body: bytes, secret: str | None = None) -> str:
    """Возвращает hex-подпись тела запроса."""
    key = (secret or settings.service_webhook_secret).encode("utf-8")
    return hmac.new(key, body, hashlib.sha256).hexdigest()


def verify_signature(body: bytes, signature: str | None, secret: str | None = None) -> None:
    """Проверяет подпись; при несовпадении бросает BadRequestError.

    Сравнение — через ``hmac.compare_digest`` (защита от timing-атак).
    """
    if not signature:
        raise BadRequestError("Отсутствует подпись вебхука")
    expected = sign_payload(body, secret)
    if not hmac.compare_digest(expected, signature):
        raise BadRequestError("Неверная подпись вебхука")
