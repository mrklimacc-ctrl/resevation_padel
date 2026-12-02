"""Русскоязычные шаблоны писем и Telegram-сообщений о бронировании."""

from __future__ import annotations

import html
from dataclasses import dataclass
from datetime import datetime
from zoneinfo import ZoneInfo


CLUB_TIMEZONE = ZoneInfo("Asia/Tbilisi")


@dataclass(frozen=True, slots=True)
class NotificationContent:
    """Готовые текстовая и HTML-версии одного уведомления."""

    subject: str
    text: str
    html: str


def _local_datetime(raw: str) -> str:
    """Показывает ISO-дату и время в часовом поясе клуба."""
    moment = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    return moment.astimezone(CLUB_TIMEZONE).strftime("%d.%m.%Y %H:%M")


def _booking_details(payload: dict) -> list[str]:
    """Формирует безопасные строки с кортом, временем, слотами и ценой."""
    lines = []
    court = payload.get("court_name") or "Падел-корт"
    lines.append(f"Корт: {court}")
    business_date = payload.get("business_date")
    if business_date:
        try:
            lines.append(f"Дата: {datetime.fromisoformat(str(business_date)).strftime('%d.%m.%Y')}")
        except ValueError:
            lines.append(f"Дата: {business_date}")

    slots = payload.get("slots") or []
    for slot in slots:
        if isinstance(slot, str):
            start, end = slot, None
        elif isinstance(slot, dict):
            start, end = slot.get("slot_start"), slot.get("slot_end")
        else:
            continue
        if not start:
            continue
        try:
            period = _local_datetime(str(start))
            if end:
                period += f"–{_local_datetime(str(end)).split()[-1]}"
        except (ValueError, TypeError):
            period = str(start)
        lines.append(f"Время: {period}")

    total = payload.get("total_price")
    currency = payload.get("currency") or "GEL"
    if total is not None:
        lines.append(f"Итого: {total} {currency}")
    return lines


def render_booking_event(event_type: str, payload: dict) -> NotificationContent:
    """Рендерит подтверждение, отказ, отмену или изменение брони."""
    user = payload.get("user") or {}
    name = str(user.get("name") or "игрок").strip() or "игрок"
    event_text = {
        "booking_confirmed": (
            "Бронь подтверждена",
            "Ваша бронь корта подтверждена.",
        ),
        "booking_cancelled": (
            "Бронь отменена",
            "Бронь корта отменена.",
        ),
        "booking_failed": (
            "Не удалось забронировать корт",
            str(
                payload.get("user_message")
                or "Не удалось оформить бронь. Выбранное время может быть уже занято или временно недоступно. Попробуйте выбрать другое время."
            ),
        ),
        "booking_status_changed": (
            "Изменился статус брони",
            str(payload.get("status_message") or "Статус вашей брони изменён администратором."),
        ),
        "booking_hold_expired": (
            "Бронь снята: истекло время удержания",
            "Время удержания слота истекло, поэтому бронь автоматически снята. "
            "Если время ещё актуально, выберите слот заново.",
        ),
    }
    if event_type not in event_text:
        raise ValueError(f"Неизвестный тип уведомления: {event_type}")

    subject, lead = event_text[event_type]
    lines = [f"Здравствуйте, {name}!", "", lead, "", *_booking_details(payload), "", "Padel Centre"]
    text_body = "\n".join(lines)
    html_body = "<html><body><p>Здравствуйте, " + html.escape(name) + "!</p>"
    html_body += "<p>" + html.escape(lead) + "</p><ul>"
    html_body += "".join(f"<li>{html.escape(line)}</li>" for line in _booking_details(payload))
    html_body += "</ul><p>Padel Centre</p></body></html>"
    return NotificationContent(subject=subject, text=text_body, html=html_body)


def render_registration_event(payload: dict) -> NotificationContent:
    """Рендерит письмо/Telegram-сообщение об успешной регистрации."""
    user = payload.get("user") or {}
    name = str(user.get("name") or "игрок").strip() or "игрок"
    email = str(user.get("email") or "").strip()
    lines = [
        f"Здравствуйте, {name}!",
        "",
        "Вы успешно зарегистрированы в Padel Centre.",
    ]
    if email:
        lines.append(f"Логин: {email}")
    lines.extend(["", "Теперь вы можете бронировать корты на сайте клуба.", "", "Padel Centre"])
    text_body = "\n".join(lines)
    html_body = "<html><body><p>Здравствуйте, " + html.escape(name) + "!</p>"
    html_body += "<p>Вы успешно зарегистрированы в Padel Centre.</p>"
    if email:
        html_body += "<p>Логин: " + html.escape(email) + "</p>"
    html_body += "<p>Теперь вы можете бронировать корты на сайте клуба.</p>"
    html_body += "<p>Padel Centre</p></body></html>"
    return NotificationContent(
        subject="Регистрация в Padel Centre",
        text=text_body,
        html=html_body,
    )
