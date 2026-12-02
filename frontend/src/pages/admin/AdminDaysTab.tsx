// Админ: план открытия дней и ручное открытие/закрытие.

import { useCallback, useEffect, useState } from "react";

import { api } from "../../api";
import type { DayOpening } from "../../api/types";
import { Alert, Badge, EmptyState, errorText, Loading } from "../../components/ui";
import {
  addDays,
  clubToday,
  formatDateTime,
  formatLongDate,
  formatTime,
} from "../../utils/format";

/** Вкладка «Дни». */
export function AdminDaysTab() {
  const today = clubToday();
  const [dateFrom, setDateFrom] = useState(today);
  const [dateTo, setDateTo] = useState(addDays(today, 30));
  const [days, setDays] = useState<DayOpening[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [reloadKey, setReloadKey] = useState(0);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setError(null);
    api
      .adminDays({ date_from: dateFrom || undefined, date_to: dateTo || undefined })
      .then((result) => {
        if (!cancelled) setDays(result.items);
      })
      .catch((err) => {
        if (!cancelled) setError(errorText(err));
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [dateFrom, dateTo, reloadKey]);

  const run = useCallback(async (action: () => Promise<unknown>, success: string) => {
    setBusy(true);
    setError(null);
    setMessage(null);
    try {
      await action();
      setMessage(success);
      setReloadKey((key) => key + 1);
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy(false);
    }
  }, []);

  return (
    <section className="card stack">
      {error && <Alert variant="error">{error}</Alert>}
      {message && <Alert variant="success">{message}</Alert>}

      <div className="between wrap">
        <h2>Открытие дней</h2>
        <div className="filters compact">
          <label className="field">
            <span>С даты</span>
            <input type="date" value={dateFrom} onChange={(e) => setDateFrom(e.target.value)} />
          </label>
          <label className="field">
            <span>По дату</span>
            <input type="date" value={dateTo} onChange={(e) => setDateTo(e.target.value)} />
          </label>
        </div>
      </div>

      <p className="muted small">
        Ближайший месяц открыт сразу. Граничный день открывается автоматически в случайное
        время 10:00–19:00; здесь его можно открыть досрочно.
      </p>

      {loading && <Loading />}
      {!loading && days.length === 0 && <EmptyState title="Планов открытия нет" />}

      {!loading && days.length > 0 && (
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Дата</th>
                <th>Открытие</th>
                <th>Статус</th>
                <th>Режим</th>
                <th>Открыт в</th>
                <th>Закрыт в</th>
                <th>Действия</th>
              </tr>
            </thead>
            <tbody>
              {days.map((day) => (
                <tr key={day.id}>
                  <td>{formatLongDate(day.business_date)}</td>
                  <td>{formatDateTime(day.opens_at)}</td>
                  <td>
                    <Badge tone={day.is_open ? "success" : "warning"}>
                      {day.is_open ? "открыт" : "закрыт"}
                    </Badge>
                  </td>
                  <td>{day.mode === "manual" ? "вручную" : "авто"}</td>
                  <td>{day.opened_at ? formatTime(day.opened_at) : "—"}</td>
                  <td>{day.closed_at ? formatTime(day.closed_at) : "—"}</td>
                  <td>
                    <div className="row-actions">
                      <button
                        type="button"
                        className="btn btn-ghost btn-xs"
                        disabled={busy}
                        onClick={() =>
                          run(
                            () => api.adminOpenDay(day.business_date),
                            "День открыт для брони.",
                          )
                        }
                      >
                        Открыть
                      </button>
                      <button
                        type="button"
                        className="btn btn-ghost btn-xs"
                        disabled={busy}
                        onClick={() =>
                          run(
                            () => api.adminCloseDay(day.business_date),
                            "День закрыт для новых броней.",
                          )
                        }
                      >
                        Закрыть
                      </button>
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}
