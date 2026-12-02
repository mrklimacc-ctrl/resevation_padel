"""Тесты рабочего дня и сетки слотов."""

from __future__ import annotations

from datetime import date, datetime, time
from zoneinfo import ZoneInfo

from app.config import settings
from app.utils.datetime_utils import (
    business_date_of_slot,
    business_day_bounds,
    generate_slots,
    is_slot_aligned,
)

TBILISI = ZoneInfo("Asia/Tbilisi")


def test_business_day_bounds_cross_midnight() -> None:
    """Рабочий день 08:00–01:00 корректно переходит через полночь."""
    business_date = date(2026, 9, 8)
    start, end = business_day_bounds(business_date)
    # 08:00 по Тбилиси = 04:00 UTC; 01:00 следующего дня по Тбилиси
    # (UTC+4) = 21:00 UTC **того же** календарного дня в UTC.
    assert start == datetime(2026, 9, 8, 4, 0, tzinfo=ZoneInfo("UTC"))
    assert end == datetime(2026, 9, 8, 21, 0, tzinfo=ZoneInfo("UTC"))
    assert (end - start).total_seconds() == 17 * 3600


def test_slot_grid_has_34_slots() -> None:
    """17 часов по 30 минут = 34 слота."""
    slots = generate_slots(date(2026, 9, 8))
    assert len(slots) == 34
    assert all((end - start).total_seconds() == 30 * 60 for start, end in slots)
    # Первый слот — 08:00 локально, последний — 00:30 следующего дня.
    assert slots[0][0].astimezone(TBILISI).time() == time(8, 0)
    assert slots[-1][0].astimezone(TBILISI).time() == time(0, 30)


def test_night_slot_belongs_to_previous_business_day() -> None:
    """00:30 9 сентября относится к рабочему дню 8 сентября."""
    night_slot = datetime(2026, 9, 9, 0, 30, tzinfo=TBILISI)
    assert business_date_of_slot(night_slot) == date(2026, 9, 8)
    # А 08:00 того же дня — уже новый рабочий день.
    assert business_date_of_slot(datetime(2026, 9, 9, 8, 0, tzinfo=TBILISI)) == date(2026, 9, 9)


def test_slot_alignment() -> None:
    """Границы сетки принимаются, произвольное время — нет."""
    slots = generate_slots(date(2026, 9, 8))
    assert is_slot_aligned(slots[5][0])
    assert not is_slot_aligned(slots[5][0] + __import__("datetime").timedelta(minutes=7))
    assert settings.slot_duration_minutes == 30
