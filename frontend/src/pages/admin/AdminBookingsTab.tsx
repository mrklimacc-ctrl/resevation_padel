// Админ: список броней с фильтрами, правка флагов и ручные операции со слотами.

import { useCallback, useEffect, useState } from "react";

import { api } from "../../api";
import type { AuthUser, Booking, BookingStatus, Court, DayAvailability } from "../../api/types";
import { SlotGrid, SlotLegend } from "../../components/SlotGrid";
import { Alert, Badge, EmptyState, errorText, Loading } from "../../components/ui";
import {
  addDays,
  BOOKING_STATUS_LABELS,
  clubToday,
  DAY_STATUS_LABELS,
  formatLongDate,
  formatPrice,
  formatSlotRange,
} from "../../utils/format";

const STATUSES = [
  "",
  "held",
  "confirmed",
  "cancelled",
  "blocked",
  "expired",
  "completed",
  "no_show",
  "no_pay",
];

/** Тон бейджа статуса брони. */
function statusTone(status: string): string {
  if (status === "confirmed" || status === "completed") return "success";
  if (status === "held") return "warning";
  if (status === "cancelled" || status === "expired") return "danger";
  if (status === "no_show" || status === "no_pay") return "danger";
  return "neutral";
}

/** Прошёл ли уже слот — только тогда доступен разбор неявки/неоплаты. */
function isPastSlot(booking: Booking): boolean {
  return new Date(booking.slot_start).getTime() <= Date.now();
}

/** Вкладка «Брони». */
export function AdminBookingsTab() {
  const today = clubToday();

  const [courts, setCourts] = useState<Court[]>([]);
  const [users, setUsers] = useState<AuthUser[]>([]);

  const [dateFrom, setDateFrom] = useState(today);
  const [dateTo, setDateTo] = useState(addDays(today, 30));
  const [courtFilter, setCourtFilter] = useState("");
  const [statusFilter, setStatusFilter] = useState("");
  const [bulkStatus, setBulkStatus] = useState<"completed" | "no_show" | "no_pay">("completed");

  const [bookings, setBookings] = useState<Booking[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [reloadKey, setReloadKey] = useState(0);

  // Форма ручной брони / блокировки.
  const [formCourtId, setFormCourtId] = useState("");
  const [formDate, setFormDate] = useState(today);
  const [availability, setAvailability] = useState<DayAvailability | null>(null);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [manualUserId, setManualUserId] = useState("");
  const [manualPromo, setManualPromo] = useState("");
  const [manualNote, setManualNote] = useState("");
  const [blockReason, setBlockReason] = useState("");
  const [slotReload, setSlotReload] = useState(0);
  const [busy, setBusy] = useState(false);

  // Справочники.
  useEffect(() => {
    Promise.all([api.courts(), api.adminUsers({ limit: 200 })])
      .then(([courtList, userPage]) => {
        setCourts(courtList);
        setUsers(userPage.items);
        setFormCourtId((current) => current || courtList[0]?.id || "");
      })
      .catch((err) => setError(errorText(err)));
  }, []);

  // Список броней.
  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setError(null);
    api
      .adminBookings({
        date_from: dateFrom || undefined,
        date_to: dateTo || undefined,
        court_id: courtFilter || undefined,
        status: statusFilter ? [statusFilter] : undefined,
        limit: 200,
      })
      .then((page) => {
        if (cancelled) return;
        setBookings(page.items);
        setTotal(page.total);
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
  }, [dateFrom, dateTo, courtFilter, statusFilter, reloadKey]);

  // Доступность для формы.
  useEffect(() => {
    if (!formCourtId || !formDate) {
      setAvailability(null);
      return;
    }
    let cancelled = false;
    api
      .availability(formCourtId, formDate)
      .then((result) => {
        if (!cancelled) {
          setAvailability(result);
          setSelected(new Set());
        }
      })
      .catch((err) => {
        if (!cancelled) setError(errorText(err));
      });
    return () => {
      cancelled = true;
    };
  }, [formCourtId, formDate, slotReload]);

  const refresh = useCallback(() => {
    setReloadKey((key) => key + 1);
    setSlotReload((key) => key + 1);
  }, []);

  function toggleSlot(slotStart: string) {
    setSelected((current) => {
      const next = new Set(current);
      if (next.has(slotStart)) next.delete(slotStart);
      else next.add(slotStart);
      return next;
    });
  }

  async function runAction(action: () => Promise<unknown>, success: string) {
    setBusy(true);
    setError(null);
    setMessage(null);
    try {
      await action();
      setMessage(success);
      refresh();
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy(false);
    }
  }

  async function handleBlock() {
    if (!formCourtId || !selected.size) return;
    await runAction(
      () =>
        api.adminBlockSlots({
          court_id: formCourtId,
          business_date: formDate,
          slots: Array.from(selected),
          reason: blockReason.trim() || undefined,
        }),
      "Слоты закрыты для брони.",
    );
    setBlockReason("");
  }

  async function handleManualBooking() {
    if (!formCourtId || !selected.size || !manualUserId) return;
    const user = users.find((item) => item.id === manualUserId);
    await runAction(
      () =>
        api.adminManualBooking({
          court_id: formCourtId,
          business_date: formDate,
          slots: Array.from(selected),
          user_id: manualUserId,
          user_name: user ? `${user.first_name} ${user.last_name}` : undefined,
          user_email: user?.email,
          promo_code: manualPromo.trim() || undefined,
          admin_note: manualNote.trim() || undefined,
        }),
      "Ручная бронь создана.",
    );
    setManualPromo("");
    setManualNote("");
  }

  async function handleBulkStatus() {
    const label =
      bulkStatus === "completed" ? "Завершена" : bulkStatus === "no_show" ? "Неявка" : "Не оплачено";
    if (
      !window.confirm(
        `Перевести все прошедшие подтверждённые брони до ${dateTo || "сегодня"} в статус «${label}»?`,
      )
    ) {
      return;
    }
    setBusy(true);
    setError(null);
    setMessage(null);
    try {
      const result = await api.adminBulkStatus({
        status: bulkStatus,
        date_to: dateTo || undefined,
      });
      setMessage(`Обработано броней: ${result.updated} (групп: ${result.groups}).`);
      refresh();
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy(false);
    }
  }

  function editNote(booking: Booking) {
    const note = window.prompt("Заметка администратора", booking.admin_note ?? "");
    if (note === null) return;
    void runAction(
      () => api.adminUpdateBooking(booking.id, { admin_note: note || null }),
      "Заметка обновлена.",
    );
  }

  return (
    <div className="stack-lg">
      {error && <Alert variant="error">{error}</Alert>}
      {message && <Alert variant="success">{message}</Alert>}

      <section className="card">
        <h2>Все брони</h2>
        <div className="filters">
          <label className="field">
            <span>С даты</span>
            <input type="date" value={dateFrom} onChange={(e) => setDateFrom(e.target.value)} />
          </label>
          <label className="field">
            <span>По дату</span>
            <input type="date" value={dateTo} onChange={(e) => setDateTo(e.target.value)} />
          </label>
          <label className="field">
            <span>Корт</span>
            <select value={courtFilter} onChange={(e) => setCourtFilter(e.target.value)}>
              <option value="">Все корты</option>
              {courts.map((court) => (
                <option key={court.id} value={court.id}>
                  {court.name}
                </option>
              ))}
            </select>
          </label>
          <label className="field">
            <span>Статус</span>
            <select value={statusFilter} onChange={(e) => setStatusFilter(e.target.value)}>
              {STATUSES.map((status) => (
                <option key={status} value={status}>
                  {status ? BOOKING_STATUS_LABELS[status] ?? status : "Любой"}
                </option>
              ))}
            </select>
          </label>
        </div>

        <div className="actions-inline bulk-actions">
          <label className="field inline">
            <span>Массовый разбор прошедших</span>
            <select
              value={bulkStatus}
              onChange={(event) =>
                setBulkStatus(event.target.value as "completed" | "no_show" | "no_pay")
              }
            >
              <option value="completed">Завершена</option>
              <option value="no_show">Неявка</option>
              <option value="no_pay">Не оплачено</option>
            </select>
          </label>
          <button
            type="button"
            className="btn btn-secondary btn-sm"
            disabled={busy}
            onClick={handleBulkStatus}
          >
            Перевести прошедшие подтверждённые
          </button>
        </div>

        {loading && <Loading label="Загружаем брони…" />}
        {!loading && (
          <>
            <p className="muted small">Найдено: {total}</p>
            {bookings.length === 0 ? (
              <EmptyState title="Броней нет" hint="Измените фильтры или создайте бронь вручную." />
            ) : (
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>Дата</th>
                      <th>Время</th>
                      <th>Корт</th>
                      <th>Клиент</th>
                      <th>Статус</th>
                      <th>Оплата</th>
                      <th>Итого</th>
                      <th>Действия</th>
                    </tr>
                  </thead>
                  <tbody>
                    {bookings.map((booking) => (
                      <tr key={booking.id}>
                        <td>{formatLongDate(booking.business_date)}</td>
                        <td>{formatSlotRange(booking.slot_start, booking.slot_end)}</td>
                        <td>{booking.court_name ?? "—"}</td>
                        <td>
                          {booking.user_name ?? "—"}
                          {booking.user_email && (
                            <small className="muted block">{booking.user_email}</small>
                          )}
                          {booking.admin_note && (
                            <small className="muted block">💬 {booking.admin_note}</small>
                          )}
                        </td>
                        <td>
                          <Badge tone={statusTone(booking.status)}>
                            {BOOKING_STATUS_LABELS[booking.status] ?? booking.status}
                          </Badge>
                          {(booking.status === "no_show" || booking.status === "no_pay") && (
                            <small className="muted block">
                              {booking.penalty_resolved ? "штраф снят" : "штраф активен"}
                            </small>
                          )}
                        </td>
                        <td>
                          <Badge tone={booking.is_paid ? "success" : "neutral"}>
                            {booking.is_paid ? "оплачено" : "нет"}
                          </Badge>
                        </td>
                        <td>{formatPrice(booking.final_price, booking.currency)}</td>
                        <td>
                          <div className="row-actions">
                            {booking.status === "blocked" ? (
                              <button
                                type="button"
                                className="btn btn-ghost btn-xs"
                                disabled={busy}
                                onClick={() =>
                                  runAction(
                                    () => api.adminUnblock(booking.id),
                                    "Блок снят.",
                                  )
                                }
                              >
                                Снять блок
                              </button>
                            ) : booking.status === "held" || booking.status === "confirmed" ? (
                              <>
                                <button
                                  type="button"
                                  className="btn btn-ghost btn-xs"
                                  disabled={busy}
                                  onClick={() =>
                                    runAction(
                                      () =>
                                        api.adminUpdateBooking(booking.id, {
                                          is_paid: !booking.is_paid,
                                        }),
                                      "Оплата обновлена.",
                                    )
                                  }
                                >
                                  {booking.is_paid ? "Снять оплату" : "Отметить оплату"}
                                </button>
                                <button
                                  type="button"
                                  className="btn btn-ghost btn-xs"
                                  disabled={busy}
                                  onClick={() =>
                                    runAction(
                                      () =>
                                        api.adminUpdateBooking(booking.id, {
                                          is_confirmed: !booking.is_confirmed,
                                        }),
                                      "Статус подтверждения обновлён.",
                                    )
                                  }
                                >
                                  {booking.is_confirmed ? "Снять подтверждение" : "Подтвердить"}
                                </button>
                              </>
                            ) : null}
                            {isPastSlot(booking) &&
                              (booking.status === "held" || booking.status === "confirmed") && (
                                <select
                                  className="status-select"
                                  value=""
                                  disabled={busy}
                                  aria-label="Разобрать прошедшую бронь"
                                  onChange={(event) => {
                                    const next = event.target.value as BookingStatus;
                                    event.currentTarget.value = "";
                                    if (!next) return;
                                    void runAction(
                                      () => api.adminUpdateBooking(booking.id, { status: next }),
                                      "Статус прошедшей брони обновлён.",
                                    );
                                  }}
                                >
                                  <option value="">Разобрать…</option>
                                  <option value="completed">Завершена</option>
                                  <option value="no_show">Неявка</option>
                                  <option value="no_pay">Не оплачено</option>
                                </select>
                              )}
                            {(booking.status === "no_show" || booking.status === "no_pay") &&
                              !booking.penalty_resolved && (
                                <button
                                  type="button"
                                  className="btn btn-ghost btn-xs"
                                  disabled={busy}
                                  onClick={() =>
                                    runAction(
                                      () => api.adminResolvePenalty(booking.id),
                                      "Штраф по группе снят.",
                                    )
                                  }
                                >
                                  Снять штраф
                                </button>
                              )}
                            <button
                              type="button"
                              className="btn btn-ghost btn-xs"
                              disabled={busy}
                              onClick={() => editNote(booking)}
                            >
                              Заметка
                            </button>
                          </div>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </>
        )}
      </section>

      <section className="card">
        <h2>Слоты: ручная бронь и блокировка</h2>
        <div className="filters">
          <label className="field">
            <span>Корт</span>
            <select value={formCourtId} onChange={(e) => setFormCourtId(e.target.value)}>
              {courts.map((court) => (
                <option key={court.id} value={court.id}>
                  {court.name}
                </option>
              ))}
            </select>
          </label>
          <label className="field">
            <span>Дата</span>
            <input type="date" value={formDate} onChange={(e) => setFormDate(e.target.value)} />
          </label>
        </div>

        {availability && (
          <p className="muted small">
            {formatLongDate(availability.business_date)} ·{" "}
            {DAY_STATUS_LABELS[availability.day_status] ?? availability.day_status} · выбрано:{" "}
            {selected.size}
          </p>
        )}

        <SlotLegend />
        {availability ? (
          <SlotGrid
            availability={availability}
            selected={selected}
            onToggle={(slot) => toggleSlot(slot.slot_start)}
            compact
          />
        ) : (
          <EmptyState title="Выберите корт и дату" />
        )}

        <div className="manual-grid">
          <div className="manual-box">
            <h3>Закрыть / зарезервировать</h3>
            <label className="field">
              <span>Причина (необязательно)</span>
              <input
                value={blockReason}
                onChange={(e) => setBlockReason(e.target.value)}
                maxLength={500}
                placeholder="Например: турнир"
              />
            </label>
            <button
              type="button"
              className="btn btn-secondary"
              onClick={handleBlock}
              disabled={busy || !selected.size}
            >
              Заблокировать выбранные слоты
            </button>
          </div>

          <div className="manual-box">
            <h3>Ручная бронь за клиента</h3>
            <label className="field">
              <span>Клиент</span>
              <select value={manualUserId} onChange={(e) => setManualUserId(e.target.value)}>
                <option value="">— выберите пользователя —</option>
                {users.map((user) => (
                  <option key={user.id} value={user.id}>
                    {user.first_name} {user.last_name} ({user.email})
                  </option>
                ))}
              </select>
            </label>
            <label className="field">
              <span>Промокод (необязательно)</span>
              <input
                value={manualPromo}
                onChange={(e) => setManualPromo(e.target.value)}
                maxLength={50}
              />
            </label>
            <label className="field">
              <span>Заметка</span>
              <input value={manualNote} onChange={(e) => setManualNote(e.target.value)} />
            </label>
            <button
              type="button"
              className="btn btn-primary"
              onClick={handleManualBooking}
              disabled={busy || !selected.size || !manualUserId}
            >
              Создать ручную бронь
            </button>
          </div>
        </div>
      </section>
    </div>
  );
}
