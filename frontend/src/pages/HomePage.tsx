// Главная страница: выбор даты и корта, сводка свободных слотов.

import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";

import { api } from "../api";
import type { DayAvailability } from "../api/types";
import { Alert, Badge, errorText, Loading } from "../components/ui";
import { addDays, clubToday, DAY_STATUS_LABELS, formatLongDate, formatPrice } from "../utils/format";

// Горизонт бронирования: сегодня + 30 дней (граничный день открывается позже).
const HORIZON_DAYS = 30;

/** Превращает статус дня в тон бейджа. */
function dayTone(status: string): string {
  if (status === "open") return "success";
  if (status === "scheduled") return "warning";
  return "neutral";
}

/** Главная: карточки кортов на выбранную дату. */
export function HomePage() {
  const today = clubToday();
  const maxDate = addDays(today, HORIZON_DAYS);

  const [date, setDate] = useState(today);
  const [days, setDays] = useState<DayAvailability[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async (targetDate: string) => {
    setLoading(true);
    setError(null);
    try {
      const result = await api.allAvailability(targetDate);
      setDays(result);
    } catch (err) {
      setError(errorText(err));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load(date);
  }, [date, load]);

  function shiftDate(days: number) {
    const next = addDays(date, days);
    if (next < today || next > maxDate) return;
    setDate(next);
  }

  return (
    <div className="stack-lg">
      <section className="hero card">
        <div>
          <p className="eyebrow">Онлайн-бронирование</p>
          <h1>Забронируйте корт в Padel Club</h1>
          <p className="muted">
            Слоты по 30 минут, рабочий день с 08:00 до 01:00. Смотреть доступность можно без
            регистрации, бронирование — после входа.
          </p>
        </div>
        <div className="date-control">
          <button
            type="button"
            className="btn btn-ghost"
            onClick={() => shiftDate(-1)}
            disabled={date <= today}
            aria-label="Предыдущий день"
          >
            ←
          </button>
          <input
            type="date"
            value={date}
            min={today}
            max={maxDate}
            onChange={(event) => setDate(event.target.value || today)}
          />
          <button
            type="button"
            className="btn btn-ghost"
            onClick={() => shiftDate(1)}
            disabled={date >= maxDate}
            aria-label="Следующий день"
          >
            →
          </button>
          <button type="button" className="btn btn-secondary" onClick={() => setDate(today)}>
            Сегодня
          </button>
        </div>
        <p className="date-caption">{formatLongDate(date)}</p>
      </section>

      {error && <Alert variant="error">{error}</Alert>}
      {loading && <Loading label="Загружаем доступность…" />}

      {!loading && !error && (
        <section className="court-cards">
          {days.map((day) => {
            const free = day.slots.filter((slot) => slot.is_bookable).length;
            const prices = day.slots
              .filter((slot) => slot.is_bookable)
              .map((slot) => Number(slot.price));
            const minPrice = prices.length ? Math.min(...prices) : null;
            return (
              <article className="court-card card" key={day.court_id}>
                <header>
                  <h2>{day.court_name}</h2>
                  <Badge tone={dayTone(day.day_status)}>
                    {DAY_STATUS_LABELS[day.day_status] ?? day.day_status}
                  </Badge>
                </header>
                <div className="court-stats">
                  <div>
                    <span className="stat-value">{free}</span>
                    <span className="stat-label">свободных слотов</span>
                  </div>
                  <div>
                    <span className="stat-value">{day.slots.length}</span>
                    <span className="stat-label">всего слотов</span>
                  </div>
                  <div>
                    <span className="stat-value">
                      {minPrice !== null ? formatPrice(minPrice, "GEL") : "—"}
                    </span>
                    <span className="stat-label">минимальная цена</span>
                  </div>
                </div>
                <Link
                  className="btn btn-primary"
                  to={`/courts/${day.court_id}?date=${date}`}
                >
                  Выбрать слоты
                </Link>
              </article>
            );
          })}
          {!days.length && (
            <Alert variant="warning">Нет активных кортов. Администратор ещё не настроил клуб.</Alert>
          )}
        </section>
      )}

      <section className="how-card card">
        <h2>Как это работает</h2>
        <ol className="steps">
          <li>Выберите корт и дату.</li>
          <li>Отметьте свободные 30-минутные слоты — до 8 подряд или вразнобой.</li>
          <li>Подтвердите бронь: слот удерживается 15 минут, затем освобождается.</li>
        </ol>
      </section>
    </div>
  );
}
