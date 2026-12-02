"""Утилиты работы со временем и «рабочим днём» клуба.

Рабочий день ``D`` — интервал [D 08:00, D+1 01:00) по часовому поясу клуба
(Asia/Tbilisi). Все слоты — по 30 минут (настраивается). В БД начало слота
хранится как timestamptz, поэтому ночные слоты не «переезжают» между днями.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone

from app.config import settings


def now_utc() -> datetime:
    """Текущее время в UTC (все расчёты в БД ведём в UTC)."""
    return datetime.now(timezone.utc)


def club_now() -> datetime:
    """Текущее время в часовом поясе клуба."""
    return now_utc().astimezone(settings.club_tz)


def club_today() -> date:
    """Текущая календарная дата по времени клуба."""
    return club_now().date()


def business_day_bounds(business_date: date) -> tuple[datetime, datetime]:
    """Возвращает границы рабочего дня [start, end) в UTC.

    Конец может быть меньше начала по времени суток (01:00 следующего дня),
    поэтому дата конца сдвигается на +1 день при необходимости.
    """
    tz = settings.club_tz
    start = datetime.combine(business_date, settings.business_day_start, tzinfo=tz)
    end_date = business_date
    # Если время окончания не больше времени начала — день заканчивается
    # на следующие календарные сутки (кейс 08:00 → 01:00).
    if settings.business_day_end <= settings.business_day_start:
        end_date = business_date + timedelta(days=1)
    end = datetime.combine(end_date, settings.business_day_end, tzinfo=tz)
    return start.astimezone(timezone.utc), end.astimezone(timezone.utc)


def generate_slots(business_date: date) -> list[tuple[datetime, datetime]]:
    """Генерирует сетку слотов рабочего дня.

    Возвращает список пар (начало, конец) в UTC. Количество слотов зависит
    от настроек и не зашито в код (по умолчанию 34 слота по 30 минут).
    """
    start, end = business_day_bounds(business_date)
    step = timedelta(minutes=settings.slot_duration_minutes)
    slots: list[tuple[datetime, datetime]] = []
    cursor = start
    while cursor < end:
        slot_end = min(cursor + step, end)
        slots.append((cursor, slot_end))
        cursor += step
    return slots


def local_time_of(moment: datetime) -> time:
    """Локальное время клуба для момента (используется при подборе тарифа)."""
    return moment.astimezone(settings.club_tz).time()


def local_date_of(moment: datetime) -> date:
    """Локальная календарная дата клуба для момента."""
    return moment.astimezone(settings.club_tz).date()


def is_slot_aligned(moment: datetime) -> bool:
    """Проверяет, что момент попадает на границу сетки слотов.

    Сетка строится от начала рабочего дня, поэтому проверяем смещение
    относительно 08:00 по времени клуба.
    """
    start, end = business_day_bounds(local_date_of(moment))
    step = timedelta(minutes=settings.slot_duration_minutes)
    delta = moment.astimezone(timezone.utc) - start
    if delta < timedelta(0):
        # Момент после полуночи относится к предыдущему рабочему дню.
        start, end = business_day_bounds(local_date_of(moment) - timedelta(days=1))
        delta = moment.astimezone(timezone.utc) - start
    return (
        delta >= timedelta(0)
        and moment.astimezone(timezone.utc) < end
        and delta.total_seconds() % step.total_seconds() == 0
    )


def business_date_of_slot(slot_start: datetime) -> date:
    """Определяет рабочий день, к которому относится начало слота.

    Слоты до времени окончания рабочего дня (01:00) относятся к предыдущей
    календарной дате. Пример: 02.09 00:30 → рабочий день 01.09.
    """
    local_dt = slot_start.astimezone(settings.club_tz)
    local_t = local_dt.time()
    # Всё, что раньше времени начала рабочего дня (08:00), принадлежит
    # предыдущему рабочему дню. Это же покрывает ночные слоты 00:00–01:00.
    if local_t < settings.business_day_start:
        return local_dt.date() - timedelta(days=1)
    return local_dt.date()


def slot_duration() -> timedelta:
    """Длительность одного слота (для проверок и генерации сетки)."""
    return timedelta(minutes=settings.slot_duration_minutes)
