"""Репозиторий архива копий уведомлений."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import NotificationCopy


class NotificationCopiesRepository:
    """Читает и изменяет таблицу notification_copies."""

    def __init__(self, session: AsyncSession) -> None:
        """Принимает сессию notification-БД."""
        self.session = session

    async def create(
        self,
        *,
        event_id: str,
        event_type: str,
        kind: str,
        subject: str,
        text_body: str,
        html_body: str | None,
        payload: dict[str, Any] | None,
        recipients: list[dict[str, Any]] | None,
    ) -> None:
        """Идемпотентно сохраняет копию события или ошибки доставки."""
        statement = (
            insert(NotificationCopy)
            .values(
                event_id=event_id,
                event_type=event_type,
                kind=kind,
                subject=subject[:300],
                text_body=text_body,
                html_body=html_body,
                payload=payload,
                recipients=recipients,
            )
            .on_conflict_do_nothing(constraint="uq_notification_copy_event_kind")
        )
        await self.session.execute(statement)
        await self.session.commit()

    async def list(
        self,
        *,
        limit: int,
        offset: int,
        is_read: bool | None = None,
        event_type: str | None = None,
        kind: str | None = None,
    ) -> tuple[list[NotificationCopy], int, int]:
        """Возвращает страницу копий, общее и непрочитанное количество."""
        filters = []
        if is_read is not None:
            filters.append(NotificationCopy.is_read.is_(is_read))
        if event_type:
            filters.append(NotificationCopy.event_type == event_type)
        if kind:
            filters.append(NotificationCopy.kind == kind)

        total = (
            await self.session.execute(
                select(func.count()).select_from(NotificationCopy).where(*filters)
            )
        ).scalar_one()
        unread = (
            await self.session.execute(
                select(func.count())
                .select_from(NotificationCopy)
                .where(NotificationCopy.is_read.is_(False))
            )
        ).scalar_one()
        rows = list(
            (
                await self.session.execute(
                    select(NotificationCopy)
                    .where(*filters)
                    .order_by(NotificationCopy.created_at.desc(), NotificationCopy.id.desc())
                    .limit(limit)
                    .offset(offset)
                )
            ).scalars().all()
        )
        return rows, int(total), int(unread)

    async def get(self, copy_id: uuid.UUID) -> NotificationCopy | None:
        """Возвращает копию по идентификатору."""
        return await self.session.get(NotificationCopy, copy_id)

    async def set_read(
        self, copy_id: uuid.UUID, is_read: bool, now: datetime
    ) -> NotificationCopy | None:
        """Меняет признак прочтения и время прочтения копии."""
        row = await self.session.get(NotificationCopy, copy_id, with_for_update=True)
        if row is None:
            return None
        row.is_read = is_read
        row.read_at = now if is_read else None
        row.updated_at = now
        await self.session.commit()
        await self.session.refresh(row)
        return row
