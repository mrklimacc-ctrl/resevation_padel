// Личный кабинет: предстоящие брони, частичная/полная отмена, история входов.

import { useCallback, useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";

import { api } from "../api";
import type { AuthEvent, Booking } from "../api/types";
import { useAuth } from "../auth/AuthContext";
import { Alert, Badge, EmptyState, errorText, Loading } from "../components/ui";
import {
  BOOKING_STATUS_LABELS,
  formatDateTime,
  formatLongDate,
  formatPrice,
  formatSlotRange,
} from "../utils/format";

/** Группирует строки броней по group_id. */
function groupBookings(bookings: Booking[]) {
  const map = new Map<string, Booking[]>();
  for (const booking of bookings) {
    const rows = map.get(booking.group_id) ?? [];
    rows.push(booking);
    map.set(booking.group_id, rows);
  }
  return Array.from(map.entries()).map(([groupId, rows]) => {
    const active = rows.filter((row) => row.status === "held" || row.status === "confirmed");
    const status = active.length
      ? active.some((row) => row.status === "held")
        ? "held"
        : "confirmed"
      : rows[0]?.status ?? "cancelled";
    return {
      groupId,
      rows,
      status,
      total: rows.reduce((sum, row) => sum + Number(row.final_price), 0),
      currency: rows[0]?.currency ?? "GEL",
      courtName: rows[0]?.court_name ?? "Корт",
      businessDate: rows[0]?.business_date ?? "",
    };
  });
}

/** Тон бейджа для статуса брони. */
function bookingTone(status: string): string {
  if (status === "confirmed" || status === "completed") return "success";
  if (status === "held") return "warning";
  if (status === "no_show" || status === "no_pay") return "danger";
  if (status === "cancelled" || status === "expired") return "danger";
  return "neutral";
}

/** Страница «Мои брони». */
export function CabinetPage() {
  const { user } = useAuth();
  const [includePast, setIncludePast] = useState(false);
  const [bookings, setBookings] = useState<Booking[]>([]);
  const [events, setEvents] = useState<AuthEvent[]>([]);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [reason, setReason] = useState("");
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [my, history] = await Promise.all([
        api.myBookings(includePast),
        api.myAuthEvents(20),
      ]);
      setBookings(my.items);
      setEvents(history);
      setSelected(new Set());
    } catch (err) {
      setError(errorText(err));
    } finally {
      setLoading(false);
    }
  }, [includePast]);

  useEffect(() => {
    void load();
  }, [load]);

  const groups = useMemo(() => groupBookings(bookings), [bookings]);
  const hasUnresolvedPenalty = bookings.some(
    (booking) =>
      (booking.status === "no_show" || booking.status === "no_pay") &&
      !booking.penalty_resolved,
  );

  function toggleBooking(booking: Booking) {
    if (booking.status !== "held" && booking.status !== "confirmed") return;
    setSelected((current) => {
      const next = new Set(current);
      if (next.has(booking.id)) next.delete(booking.id);
      else next.add(booking.id);
      return next;
    });
  }

  async function cancelSelected() {
    if (!selected.size) return;
    setBusy(true);
    setError(null);
    setMessage(null);
    try {
      await api.cancelBookings(Array.from(selected), reason.trim() || undefined);
      setMessage("Выбранные слоты отменены.");
      setReason("");
      await load();
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy(false);
    }
  }

  async function cancelGroup(groupId: string) {
    if (!window.confirm("Отменить всю группу слотов?")) return;
    setBusy(true);
    setError(null);
    setMessage(null);
    try {
      await api.cancelGroup(groupId, reason.trim() || undefined);
      setMessage("Группа броней отменена.");
      setReason("");
      await load();
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="stack-lg">
      <section className="card between wrap">
        <div>
          <h1>Личный кабинет</h1>
          {user && (
            <p className="muted">
              {user.first_name} {user.last_name} · {user.email}
              {user.telegram_username ? ` · ${user.telegram_username}` : ""}
            </p>
          )}
        </div>
        <label className="field inline checkbox">
          <input
            type="checkbox"
            checked={includePast}
            onChange={(event) => setIncludePast(event.target.checked)}
          />
          <span>Показать прошедшие</span>
        </label>
      </section>

      {error && <Alert variant="error">{error}</Alert>}
      {message && <Alert variant="success">{message}</Alert>}
      {hasUnresolvedPenalty && (
        <Alert variant="warning">
          У вас есть брони с отметкой «Неявка» или «Не оплачено». Пожалуйста,
          свяжитесь с администратором клуба: до решения вопроса новое
          бронирование может быть недоступно.
        </Alert>
      )}

      <section className="card">
        <div className="between wrap">
          <h2>Мои брони</h2>
          <div className="actions-inline">
            <input
              className="reason-input"
              value={reason}
              onChange={(event) => setReason(event.target.value)}
              placeholder="Причина отмены (необязательно)"
              maxLength={500}
            />
            <button
              type="button"
              className="btn btn-danger btn-sm"
              onClick={cancelSelected}
              disabled={busy || selected.size === 0}
            >
              Отменить выбранные ({selected.size})
            </button>
          </div>
        </div>

        {loading && <Loading />}
        {!loading && groups.length === 0 && (
          <EmptyState
            title="Пока нет предстоящих броней"
            hint="Выберите корт и дату на главной странице."
          />
        )}

        <div className="booking-groups">
          {groups.map((group) => (
            <article className="booking-group" key={group.groupId}>
              <header className="between wrap">
                <div>
                  <strong>{group.courtName}</strong>
                  <span className="muted"> · {formatLongDate(group.businessDate)}</span>
                  <Badge tone={bookingTone(group.status)}>
                    {BOOKING_STATUS_LABELS[group.status] ?? group.status}
                  </Badge>
                </div>
                <div className="group-total">
                  {formatPrice(group.total, group.currency)}
                </div>
              </header>

              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th />
                      <th>Время</th>
                      <th>Цена</th>
                      <th>Скидка</th>
                      <th>Итого</th>
                      <th>Статус</th>
                    </tr>
                  </thead>
                  <tbody>
                    {group.rows.map((row) => {
                      const selectable = row.status === "held" || row.status === "confirmed";
                      return (
                        <tr key={row.id}>
                          <td>
                            <input
                              type="checkbox"
                              checked={selected.has(row.id)}
                              disabled={!selectable}
                              onChange={() => toggleBooking(row)}
                            />
                          </td>
                          <td>{formatSlotRange(row.slot_start, row.slot_end)}</td>
                          <td>{formatPrice(row.base_price, group.currency)}</td>
                          <td>
                            {Number(row.discount_amount) > 0
                              ? `−${formatPrice(row.discount_amount, group.currency)}`
                              : "—"}
                          </td>
                          <td>{formatPrice(row.final_price, group.currency)}</td>
                          <td>
                            <Badge tone={bookingTone(row.status)}>
                              {BOOKING_STATUS_LABELS[row.status] ?? row.status}
                            </Badge>
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>

              <div className="actions">
                {(group.status === "held" || group.status === "confirmed") && (
                  <button
                    type="button"
                    className="btn btn-ghost btn-sm"
                    onClick={() => cancelGroup(group.groupId)}
                    disabled={busy}
                  >
                    Отменить всю группу
                  </button>
                )}
                {group.status === "held" && (
                  <Link className="btn btn-primary btn-sm" to={`/checkout/${group.groupId}`}>
                    Подтвердить бронь
                  </Link>
                )}
              </div>
            </article>
          ))}
        </div>
      </section>

      <section className="card">
        <h2>История авторизаций</h2>
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Дата и время</th>
                <th>Событие</th>
                <th>Результат</th>
                <th>IP</th>
              </tr>
            </thead>
            <tbody>
              {events.map((event) => (
                <tr key={event.id}>
                  <td>{formatDateTime(event.created_at)}</td>
                  <td>{event.event_type}</td>
                  <td>
                    <Badge tone={event.success ? "success" : "danger"}>
                      {event.success ? "успешно" : "ошибка"}
                    </Badge>
                  </td>
                  <td>{event.ip_address ?? "—"}</td>
                </tr>
              ))}
              {!events.length && (
                <tr>
                  <td colSpan={4} className="muted">
                    История пока пуста.
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </section>
    </div>
  );
}
