"""Публичные эндпоинты: корты и карта доступности (без авторизации)."""

from __future__ import annotations

import uuid
from datetime import date

from fastapi import APIRouter, Depends, Query

from app.api.deps import get_optional_principal
from app.schemas.bookings import DayAvailabilityOut
from app.schemas.courts import CourtOut
from app.security.tokens import UserPrincipal
from app.services.container import ServiceContainer, get_container
from app.services.exceptions import NotFoundError
from app.utils.datetime_utils import club_today

router = APIRouter(tags=["public"])


@router.get("/courts", response_model=list[CourtOut], summary="Список активных кортов")
async def list_courts(container: ServiceContainer = Depends(get_container)) -> list[CourtOut]:
    """Возвращает активные корты — их видно без регистрации."""
    courts = await container.courts_repo.list(active_only=True)
    return [CourtOut.model_validate(court) for court in courts]


@router.get("/courts/{court_id}", response_model=CourtOut, summary="Информация о корте")
async def get_court(
    court_id: uuid.UUID,
    container: ServiceContainer = Depends(get_container),
) -> CourtOut:
    """Возвращает корт по id; неактивные корты публично недоступны."""
    court = await container.courts_repo.get(court_id)
    if court is None or not court.is_active:
        raise NotFoundError("Корт не найден")
    return CourtOut.model_validate(court)


@router.get(
    "/courts/{court_id}/slots",
    response_model=DayAvailabilityOut,
    summary="Слоты корта на рабочий день",
)
async def court_slots(
    court_id: uuid.UUID,
    date_value: date | None = Query(default=None, alias="date"),
    container: ServiceContainer = Depends(get_container),
    principal: UserPrincipal | None = Depends(get_optional_principal),
) -> DayAvailabilityOut:
    """Возвращает сетку 30-минутных слотов с ценами и статусами.

    Смотреть можно без авторизации. Если передан токен, свои брони
    помечаются ``is_mine``.
    """
    target = date_value or club_today()
    result = await container.availability_service.get_day(
        court_id,
        target,
        viewer_id=principal.user_id if principal else None,
        viewer_role=principal.role if principal else None,
    )
    return DayAvailabilityOut.model_validate(result)


@router.get(
    "/availability",
    response_model=list[DayAvailabilityOut],
    summary="Карта доступности всех кортов на день",
)
async def all_availability(
    date_value: date | None = Query(default=None, alias="date"),
    container: ServiceContainer = Depends(get_container),
    principal: UserPrincipal | None = Depends(get_optional_principal),
) -> list[DayAvailabilityOut]:
    """Главная страница: сразу все активные корты на выбранную дату."""
    target = date_value or club_today()
    result = await container.availability_service.get_all_courts(
        target,
        viewer_id=principal.user_id if principal else None,
        viewer_role=principal.role if principal else None,
    )
    return [DayAvailabilityOut.model_validate(item) for item in result]
