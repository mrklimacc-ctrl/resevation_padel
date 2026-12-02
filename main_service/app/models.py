"""ORM-модели основного сервиса.

Таблицы: корты, тарифы, промокоды, брони (по строке на слот), план открытия
дней, outbox уведомлений, платёжные транзакции и аудит действий админов.

Ключевая гарантия от гонок — частичный уникальный индекс
``uq_bookings_active_slot``: на пару (court_id, slot_start) может существовать
только одна активная строка (hold/confirmed/blocked). Отменённые, истёкшие
и просроченные холды в индекс не попадают, поэтому слот освобождается.
"""

from __future__ import annotations

import enum
import uuid
from datetime import date, datetime, time
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Enum as SAEnum,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    SmallInteger,
    String,
    Text,
    Time,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


class UserRole(str, enum.Enum):
    """Роль пользователя (значение приходит из auth-сервиса в JWT)."""

    USER = "user"
    ADMIN = "admin"


class BookingStatus(str, enum.Enum):
    """Жизненный цикл строки брони (одна строка = один 30-минутный слот)."""

    HELD = "held"            # слот временно удержан пользователем
    CONFIRMED = "confirmed"  # бронь подтверждена (по умолчанию сразу)
    CANCELLED = "cancelled"  # отменена пользователем или админом
    EXPIRED = "expired"      # холд истёк и был снят воркером
    BLOCKED = "blocked"      # слот закрыт/зарезервирован админом
    # ИЗМЕНЕНО: добавлены статусы для разбора прошедших броней админом.
    COMPLETED = "completed"  # бронь успешно завершена
    NO_SHOW = "no_show"      # клиент не пришёл
    NO_PAY = "no_pay"        # клиент не оплатил


class PaymentStatus(str, enum.Enum):
    """Статус оплаты брони (оплата пока не реализована, поле заложено)."""

    UNPAID = "unpaid"
    PENDING = "pending"
    PAID = "paid"
    REFUNDED = "refunded"
    FAILED = "failed"


class PaymentTransactionStatus(str, enum.Enum):
    """Статус платёжной транзакции во внутренней таблице."""

    PENDING = "pending"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    REFUNDED = "refunded"


class DiscountType(str, enum.Enum):
    """Тип скидки промокода: процент или фиксированная сумма."""

    PERCENT = "percent"
    FIXED = "fixed"


class OpeningMode(str, enum.Enum):
    """Способ открытия дня: автоматический или ручной (админ)."""

    AUTO = "auto"
    MANUAL = "manual"


class OutboxStatus(str, enum.Enum):
    """Статус события в outbox уведомлений."""

    PENDING = "pending"
    SENT = "sent"
    FAILED = "failed"
    DISCARDED = "discarded"


class BookingSource(str, enum.Enum):
    """Кто создал бронь: пользователь, админ или система."""

    USER = "user"
    ADMIN = "admin"
    SYSTEM = "system"


# Общий «активный» набор статусов для частичного уникального индекса.
# Должен совпадать со значениями BookingStatus (см. values_callable ниже).
ACTIVE_BOOKING_STATUSES_SQL = "status IN ('held', 'confirmed', 'blocked')"


class Court(Base):
    """Падел-корт. Количество кортов не зашито в логику: добавляется админом."""

    __tablename__ = "courts"

    id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(100), unique=True, nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )

    # Тарифы и брони удаляются каскадом вместе с кортом (историю броней
    # удалять нельзя, поэтому в сервисе запрещаем удаление корта с бронями).
    price_rules: Mapped[list["PriceRule"]] = relationship(back_populates="court")
    bookings: Mapped[list["Booking"]] = relationship(back_populates="court")


class PriceRule(Base):
    """Тариф на слот: день недели + интервал времени (+ опционально корт).

    ``court_id = NULL`` означает «для всех кортов». При поиске цены
    приоритет у правила конкретного корта, затем у более позднего valid_from.
    Время half-open: [start_time, end_time).
    """

    __tablename__ = "price_rules"
    __table_args__ = (
        CheckConstraint("weekday >= 0 AND weekday <= 6", name="ck_price_rules_weekday"),
        CheckConstraint("price >= 0", name="ck_price_rules_price_non_negative"),
        CheckConstraint("start_time < end_time", name="ck_price_rules_time_range"),
        Index("ix_price_rules_lookup", "court_id", "weekday", "start_time"),
    )

    id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    court_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("courts.id", ondelete="CASCADE"), nullable=True
    )
    # 0 = понедельник, 6 = воскресенье (как в Python datetime.weekday()).
    weekday: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    start_time: Mapped[time] = mapped_column(Time, nullable=False)
    end_time: Mapped[time] = mapped_column(Time, nullable=False)
    price: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, server_default=text("'GEL'"))
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
    valid_from: Mapped[date | None] = mapped_column(Date)
    valid_to: Mapped[date | None] = mapped_column(Date)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )

    court: Mapped[Court | None] = relationship(back_populates="price_rules")


class PromoCode(Base):
    """Промокод: простая скидка (процент или фиксированная сумма).

    Заложена база под акции; сложные условия (лимит на пользователя,
    привязка к корту/времени) можно добавить отдельными полями позже.
    """

    __tablename__ = "promo_codes"
    __table_args__ = (
        CheckConstraint("discount_value > 0", name="ck_promo_codes_value_positive"),
        CheckConstraint("used_count >= 0", name="ck_promo_codes_used_non_negative"),
    )

    id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    # Храним код в верхнем регистре, чтобы сравнение было регистронезависимым.
    code: Mapped[str] = mapped_column(String(50), unique=True, nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    discount_type: Mapped[DiscountType] = mapped_column(
        SAEnum(DiscountType, native_enum=False, length=20, values_callable=lambda e: [x.value for x in e]),
        nullable=False,
    )
    discount_value: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    valid_from: Mapped[date | None] = mapped_column(Date)
    valid_to: Mapped[date | None] = mapped_column(Date)
    max_uses: Mapped[int | None] = mapped_column(Integer)
    used_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )


class Booking(Base):
    """Бронь одного тайм-слота.

    Слоты, выбранные одной операцией, объединены ``group_id``. Это позволяет
    отменять как всю группу, так и отдельные слоты (частичная отмена).
    Цена/скидка фиксируются на момент создания (снапшот).
    """

    __tablename__ = "bookings"
    __table_args__ = (
        CheckConstraint("slot_end > slot_start", name="ck_bookings_slot_range"),
        CheckConstraint("base_price >= 0", name="ck_bookings_base_price_non_negative"),
        CheckConstraint("discount_amount >= 0", name="ck_bookings_discount_non_negative"),
        CheckConstraint("final_price >= 0", name="ck_bookings_final_price_non_negative"),
        Index("ix_bookings_court_date", "court_id", "business_date"),
        Index("ix_bookings_user_date", "user_id", "business_date"),
        Index("ix_bookings_group", "group_id"),
        Index("ix_bookings_status", "status"),
        Index("ix_bookings_user_penalties", "user_id", "penalty_resolved"),
        # Главная защита от гонок: одна активная бронь на слот.
        Index(
            "uq_bookings_active_slot",
            "court_id",
            "slot_start",
            unique=True,
            postgresql_where=text(ACTIVE_BOOKING_STATUSES_SQL),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    court_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("courts.id", ondelete="RESTRICT"), nullable=False
    )
    # Владелец брони. Для админского блока слота может быть NULL.
    user_id: Mapped[uuid.UUID | None] = mapped_column(PGUUID(as_uuid=True))
    # Снапшот имени: auth-сервис имеет отдельную БД, JOIN невозможен.
    user_name: Mapped[str | None] = mapped_column(String(200))
    # Снапшот email — нужен уведомлениям без обращения в auth-сервис.
    user_email: Mapped[str | None] = mapped_column(String(255))
    # ИЗМЕНЕНО: chat_id копируется из подтверждённого JWT для будущих уведомлений.
    user_telegram_chat_id: Mapped[str | None] = mapped_column(String(32))
    # Кто фактически создал строку (пользователь или админ).
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(PGUUID(as_uuid=True))
    created_by_role: Mapped[str] = mapped_column(String(20), nullable=False, server_default=text("'user'"))

    business_date: Mapped[date] = mapped_column(Date, nullable=False)
    slot_start: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    slot_end: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    status: Mapped[BookingStatus] = mapped_column(
        SAEnum(BookingStatus, native_enum=False, length=20, values_callable=lambda e: [x.value for x in e]),
        nullable=False,
        server_default=text("'held'"),
    )

    base_price: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    discount_amount: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False, server_default=text("0"))
    final_price: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, server_default=text("'GEL'"))
    promo_code_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("promo_codes.id", ondelete="SET NULL")
    )
    # Место под будущие автоматические акции (условия, источник скидки).
    discount_meta: Mapped[dict | None] = mapped_column(JSONB)

    is_confirmed: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
    is_paid: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    payment_status: Mapped[PaymentStatus] = mapped_column(
        SAEnum(PaymentStatus, native_enum=False, length=20, values_callable=lambda e: [x.value for x in e]),
        nullable=False,
        server_default=text("'unpaid'"),
    )
    payment_id: Mapped[str | None] = mapped_column(String(100))

    hold_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancelled_by_id: Mapped[uuid.UUID | None] = mapped_column(PGUUID(as_uuid=True))
    cancelled_by_role: Mapped[str | None] = mapped_column(String(20))
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancel_reason: Mapped[str | None] = mapped_column(String(500))
    admin_note: Mapped[str | None] = mapped_column(Text)

    # ИЗМЕНЕНО: скрытый штрафной балл за no_show/no_pay. Пользователю
    # показывается только сам факт неявки/неоплаты, но не количество баллов.
    penalty_points: Mapped[int] = mapped_column(SmallInteger, nullable=False, server_default=text("0"))
    penalty_resolved: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    penalty_resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    penalty_resolved_by_id: Mapped[uuid.UUID | None] = mapped_column(PGUUID(as_uuid=True))

    source: Mapped[BookingSource] = mapped_column(
        SAEnum(BookingSource, native_enum=False, length=20, values_callable=lambda e: [x.value for x in e]),
        nullable=False,
        server_default=text("'user'"),
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )

    court: Mapped[Court] = relationship(back_populates="bookings")
    promo_code: Mapped[PromoCode | None] = relationship()


class BookingDayOpening(Base):
    """План открытия рабочего дня для бронирования.

    День считается доступным, когда ``is_open = true`` и ``opens_at <= now``.
    Строка создаётся заранее (за ``day_open_plan_lead_days`` дней) со случайным
    временем 10:00–19:00 по времени клуба; рестарт сервиса время не меняет.
    """

    __tablename__ = "booking_day_openings"
    __table_args__ = (
        UniqueConstraint("business_date", name="uq_booking_day_openings_date"),
        Index("ix_booking_day_openings_pending", "is_open", "opens_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    business_date: Mapped[date] = mapped_column(Date, nullable=False)
    opens_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    is_open: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    opened_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    closed_by_id: Mapped[uuid.UUID | None] = mapped_column(PGUUID(as_uuid=True))
    mode: Mapped[OpeningMode] = mapped_column(
        SAEnum(OpeningMode, native_enum=False, length=20, values_callable=lambda e: [x.value for x in e]),
        nullable=False,
        server_default=text("'auto'"),
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )


class NotificationOutbox(Base):
    """Transaction outbox для уведомлений.

    Событие пишется в той же транзакции, что и изменение брони, а Celery
    позже доставляет его в notification-сервис (at-least-once). Это исключает
    потерю уведомления при падении процесса между коммитом и отправкой.
    """

    __tablename__ = "notification_outbox"
    __table_args__ = (Index("ix_notification_outbox_pending", "status", "scheduled_at"),)

    id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    event_type: Mapped[str] = mapped_column(String(50), nullable=False)
    aggregate_id: Mapped[str] = mapped_column(String(100), nullable=False)
    payload: Mapped[dict] = mapped_column(JSONB, nullable=False)
    status: Mapped[OutboxStatus] = mapped_column(
        SAEnum(OutboxStatus, native_enum=False, length=20, values_callable=lambda e: [x.value for x in e]),
        nullable=False,
        server_default=text("'pending'"),
    )
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    last_error: Mapped[str | None] = mapped_column(Text)
    scheduled_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Результат доставки, о котором сообщает notification-сервис обратным вебхуком.
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    delivery_error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )


class PaymentTransaction(Base):
    """Платёжная транзакция (пока — заглушка payment-сервиса).

    Реальный провайдер заменит ``provider``/``external_id``, а вебхук
    обновит статус и связанные брони.
    """

    __tablename__ = "payment_transactions"

    id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    booking_group_id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False, index=True)
    user_id: Mapped[uuid.UUID | None] = mapped_column(PGUUID(as_uuid=True))
    amount: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, server_default=text("'GEL'"))
    status: Mapped[PaymentTransactionStatus] = mapped_column(
        SAEnum(
            PaymentTransactionStatus,
            native_enum=False,
            length=20,
            values_callable=lambda e: [x.value for x in e],
        ),
        nullable=False,
        server_default=text("'pending'"),
    )
    provider: Mapped[str] = mapped_column(String(50), nullable=False, server_default=text("'stub'"))
    external_id: Mapped[str | None] = mapped_column(String(100), unique=True)
    payload: Mapped[dict | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )


class IdempotencyRecord(Base):
    """Сохранённый ответ на mutating-запрос с ``Idempotency-Key``.

    Таблица нужна для at-least-once: если клиент повторит запрос после
    сетевого сбоя, сервис вернёт уже сохранённый ответ и не выполнит
    бронирование/отмену/смену статуса второй раз.
    """

    __tablename__ = "idempotency_records"
    __table_args__ = (
        UniqueConstraint("idempotency_key", name="uq_idempotency_records_key"),
        Index("ix_idempotency_records_expires", "expires_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    idempotency_key: Mapped[str] = mapped_column(String(255), nullable=False)
    user_id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    method: Mapped[str] = mapped_column(String(10), nullable=False)
    path: Mapped[str] = mapped_column(String(500), nullable=False)
    request_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default=text("'processing'"))
    response_status: Mapped[int | None] = mapped_column(Integer)
    response_body: Mapped[str | None] = mapped_column(Text)
    response_content_type: Mapped[str | None] = mapped_column(String(100))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class AuditLog(Base):
    """Аудит значимых действий (в первую очередь — действий администратора)."""

    __tablename__ = "audit_log"
    __table_args__ = (Index("ix_audit_log_entity", "entity_type", "entity_id"),)

    id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    actor_id: Mapped[uuid.UUID | None] = mapped_column(PGUUID(as_uuid=True))
    actor_email: Mapped[str | None] = mapped_column(String(255))
    actor_role: Mapped[str | None] = mapped_column(String(20))
    action: Mapped[str] = mapped_column(String(100), nullable=False)
    entity_type: Mapped[str] = mapped_column(String(50), nullable=False)
    entity_id: Mapped[str | None] = mapped_column(String(100))
    payload: Mapped[dict | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
