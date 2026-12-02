"""Pydantic-схемы плана открытия дней."""

from __future__ import annotations

import uuid
from datetime import date, datetime

from pydantic import BaseModel, ConfigDict

from app.models import OpeningMode


class DayOpeningOut(BaseModel):
    """План открытия дня."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    business_date: date
    opens_at: datetime
    is_open: bool
    opened_at: datetime | None
    closed_at: datetime | None
    mode: OpeningMode


class DaysOut(BaseModel):
    """Список планов открытия."""

    items: list[DayOpeningOut]
