"""Таблицы дедупликации, результатов доставки и архива уведомлений."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, Index, Integer, String, Text, UniqueConstraint, func, text
from sqlalchemy.dialects.postgresql import JSONB, UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class NotificationDelivery(Base):
    """Состояние доставки конкретного события одному каналу/получателю."""

    __tablename__ = "notification_deliveries"
    __table_args__ = (
        UniqueConstraint("event_id", "channel", "recipient", name="uq_notification_delivery_target"),
        Index("ix_notification_delivery_status_created", "status", "created_at"),
        Index("ix_notification_delivery_recipient", "channel", "recipient", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    event_id: Mapped[str] = mapped_column(String(100), nullable=False)
    event_type: Mapped[str] = mapped_column(String(50), nullable=False)
    channel: Mapped[str] = mapped_column(String(20), nullable=False)
    recipient: Mapped[str] = mapped_column(String(320), nullable=False)
    subject: Mapped[str | None] = mapped_column(String(300))
    text_body: Mapped[str] = mapped_column(Text, nullable=False)
    html_body: Mapped[str | None] = mapped_column(Text)
    visible_to: Mapped[str | None] = mapped_column(String(320))
    visible_cc: Mapped[str | None] = mapped_column(String(320))
    status: Mapped[str] = mapped_column(String(30), nullable=False, server_default=text("'pending'"))
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    last_error: Mapped[str | None] = mapped_column(Text)
    is_permanent: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )


class NotificationRecipient(Base):
    """Долговременное отключение адреса/чата после постоянной ошибки."""

    __tablename__ = "notification_recipients"
    __table_args__ = (UniqueConstraint("channel", "recipient", name="uq_notification_recipient"),)

    id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    channel: Mapped[str] = mapped_column(String(20), nullable=False)
    recipient: Mapped[str] = mapped_column(String(320), nullable=False)
    is_disabled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    disable_reason: Mapped[str | None] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )


class NotificationCopy(Base):
    """Копия уведомления для админ-панели.

    ИЗМЕНЕНО: административные копии больше не отправляются по email/Telegram
    на зашитый адрес. Вместо этого каждое отрендеренное событие (а также
    ошибка доставки) сохраняется в отдельной таблице notification-БД и
    доступно через admin API.
    """

    __tablename__ = "notification_copies"
    __table_args__ = (
        UniqueConstraint("event_id", "kind", name="uq_notification_copy_event_kind"),
        Index("ix_notification_copies_created", "created_at"),
        Index("ix_notification_copies_unread", "is_read", "created_at"),
        Index("ix_notification_copies_event_type", "event_type", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    event_id: Mapped[str] = mapped_column(String(100), nullable=False)
    event_type: Mapped[str] = mapped_column(String(50), nullable=False)
    # event — копия пользовательского уведомления; delivery_error — служебная ошибка.
    kind: Mapped[str] = mapped_column(String(30), nullable=False, server_default=text("'event'"))
    subject: Mapped[str] = mapped_column(String(300), nullable=False)
    text_body: Mapped[str] = mapped_column(Text, nullable=False)
    html_body: Mapped[str | None] = mapped_column(Text)
    payload: Mapped[dict | None] = mapped_column(JSONB)
    recipients: Mapped[list | None] = mapped_column(JSONB)
    is_read: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )
