"""Pydantic-схемы admin API архива уведомлений."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class NotificationCopyOut(BaseModel):
    """Копия уведомления, которую видит администратор в панели."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    event_id: str
    event_type: str
    kind: str
    subject: str
    text_body: str
    html_body: str | None = None
    payload: dict[str, Any] | None = None
    recipients: list[dict[str, Any]] | None = None
    is_read: bool
    read_at: datetime | None = None
    created_at: datetime


class NotificationCopyListOut(BaseModel):
    """Страница архива копий с общим и непрочитанным количеством."""

    items: list[NotificationCopyOut]
    total: int
    unread: int
    limit: int
    offset: int


class NotificationCopyUpdate(BaseModel):
    """Запрос на изменение признака прочтения копии."""

    is_read: bool = Field(description="Прочитана ли копия")
