"""Общие Pydantic-схемы основного сервиса."""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class ErrorOut(BaseModel):
    """Единый формат ошибки API."""

    code: str = Field(description="Машиночитаемый код ошибки")
    message: str = Field(description="Человекочитаемое описание")
    details: dict = Field(default_factory=dict, description="Дополнительные детали")


class HealthOut(BaseModel):
    """Ответ health-check."""

    status: str
    service: str
    env: str
    time: datetime


class PageOut(BaseModel):
    """Метаданные пагинации."""

    model_config = ConfigDict(from_attributes=True)

    total: int
    limit: int
    offset: int


class AuditOut(BaseModel):
    """Запись аудита действий администратора."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    actor_id: uuid.UUID | None
    actor_email: str | None
    actor_role: str | None
    action: str
    entity_type: str
    entity_id: str | None
    payload: dict | None
    created_at: datetime
