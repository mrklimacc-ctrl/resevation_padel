// Работа с датами и деньгами. Все даты показываем в часовом поясе клуба
// (Asia/Tbilisi, UTC+4), независимо от пояса браузера.

import type { Money } from "../api/types";

export const CLUB_TIMEZONE = "Asia/Tbilisi";

const dateFormatter = new Intl.DateTimeFormat("en-CA", {
  timeZone: CLUB_TIMEZONE,
  year: "numeric",
  month: "2-digit",
  day: "2-digit",
});

const timeFormatter = new Intl.DateTimeFormat("ru-RU", {
  timeZone: CLUB_TIMEZONE,
  hour: "2-digit",
  minute: "2-digit",
  hour12: false,
});

const weekdayFormatter = new Intl.DateTimeFormat("ru-RU", {
  timeZone: CLUB_TIMEZONE,
  weekday: "short",
});

const longDateFormatter = new Intl.DateTimeFormat("ru-RU", {
  timeZone: CLUB_TIMEZONE,
  day: "numeric",
  month: "long",
  year: "numeric",
  weekday: "long",
});

/** Сегодняшняя дата клуба в формате YYYY-MM-DD. */
export function clubToday(): string {
  return dateFormatter.format(new Date());
}

/** Добавляет дни к ISO-дате (YYYY-MM-DD). */
export function addDays(isoDate: string, days: number): string {
  const date = new Date(`${isoDate}T12:00:00Z`);
  date.setUTCDate(date.getUTCDate() + days);
  return date.toISOString().slice(0, 10);
}

/** Время слота в часовом поясе клуба. */
export function formatTime(iso: string): string {
  return timeFormatter.format(new Date(iso));
}

/** Диапазон времени слота, например «19:30–20:00». */
export function formatSlotRange(start: string, end: string): string {
  return `${formatTime(start)}–${formatTime(end)}`;
}

/** Длинная дата для заголовков. */
export function formatLongDate(isoDate: string): string {
  return longDateFormatter.format(new Date(`${isoDate}T12:00:00Z`));
}

/** Короткий день недели. */
export function formatWeekday(isoDate: string): string {
  return weekdayFormatter.format(new Date(`${isoDate}T12:00:00Z`));
}

/** Дата+время события в поясе клуба. */
export function formatDateTime(iso: string): string {
  return `${dateFormatter.format(new Date(iso))} ${timeFormatter.format(new Date(iso))}`;
}

/** Денежная сумма без валюты. */
export function formatMoney(value: Money): string {
  return Number(value).toFixed(2);
}

/** Денежная сумма с валютой. */
export function formatPrice(value: Money, currency = "GEL"): string {
  return `${formatMoney(value)} ${currency}`;
}

/** Человекочитаемый статус слота. */
export const SLOT_STATUS_LABELS: Record<string, string> = {
  free: "Свободно",
  held: "Удерживается",
  booked: "Занято",
  blocked: "Закрыто",
  past: "Прошло",
  closed: "Недоступно",
};

/** Человекочитаемый статус дня. */
export const DAY_STATUS_LABELS: Record<string, string> = {
  open: "День открыт",
  closed: "День закрыт",
  scheduled: "Откроется позже",
  out_of_horizon: "Вне горизонта брони",
  no_plan: "План дня не создан",
  past: "Дата уже прошла",
};

/** Человекочитаемый статус брони. */
export const BOOKING_STATUS_LABELS: Record<string, string> = {
  held: "Удерживается",
  confirmed: "Подтверждена",
  cancelled: "Отменена",
  blocked: "Блок",
  expired: "Истекла",
  completed: "Завершена",
  no_show: "Неявка",
  no_pay: "Не оплачено",
};

const WEEKDAYS = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"];

/** Название дня недели по индексу 0..6. */
export function weekdayName(index: number): string {
  return WEEKDAYS[index] ?? String(index);
}
