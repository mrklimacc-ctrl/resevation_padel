// Страница брони: проверка холда и подтверждение (оплата пока заглушка).

import { useCallback, useEffect, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";

import { api } from "../api";
import type { GroupResponse } from "../api/types";
import { Alert, Badge, errorText, Loading } from "../components/ui";
import {
  BOOKING_STATUS_LABELS,
  formatLongDate,
  formatPrice,
  formatSlotRange,
} from "../utils/format";

/** Экран подтверждения брони. */
export function CheckoutPage() {
  const { groupId = "" } = useParams();
  const navigate = useNavigate();

  const [group, setGroup] = useState<GroupResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [done, setDone] = useState(false);
  const [secondsLeft, setSecondsLeft] = useState<number | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      setGroup(await api.group(groupId));
    } catch (err) {
      setError(errorText(err));
    } finally {
      setLoading(false);
    }
  }, [groupId]);

  useEffect(() => {
    void load();
  }, [load]);

  // Таймер до истечения холда.
  useEffect(() => {
    if (!group?.expires_at) {
      setSecondsLeft(null);
      return;
    }
    const deadline = new Date(group.expires_at).getTime();
    const tick = () => {
      const left = Math.max(0, Math.round((deadline - Date.now()) / 1000));
      setSecondsLeft(left);
    };
    tick();
    const timer = window.setInterval(tick, 1000);
    return () => window.clearInterval(timer);
  }, [group?.expires_at]);

  async function handleConfirm() {
    setSubmitting(true);
    setError(null);
    try {
      const confirmed = await api.confirmHold(groupId);
      setGroup(confirmed);
      setDone(true);
    } catch (err) {
      setError(errorText(err));
      await load();
    } finally {
      setSubmitting(false);
    }
  }

  async function handleRelease() {
    setSubmitting(true);
    setError(null);
    try {
      await api.releaseHold(groupId);
      navigate("/");
    } catch (err) {
      setError(errorText(err));
    } finally {
      setSubmitting(false);
    }
  }

  if (loading) return <Loading label="Загружаем бронь…" />;
  if (error && !group) return <Alert variant="error">{error}</Alert>;
  if (!group) return <Alert variant="error">Бронь не найдена.</Alert>;

  const expired =
    group.status === "held" && secondsLeft !== null && secondsLeft <= 0;
  const active = group.status === "held" && !expired;

  const total = group.bookings.reduce((sum, row) => sum + Number(row.final_price), 0);
  const discount = group.bookings.reduce((sum, row) => sum + Number(row.discount_amount), 0);
  const currency = group.currency;
  const businessDate = group.bookings[0]?.business_date;

  return (
    <div className="stack-lg narrow">
      <div className="breadcrumbs">
        <Link to="/">← На главную</Link>
      </div>

      <section className="card">
        <h1>Подтверждение брони</h1>
        {businessDate && <p className="muted">{formatLongDate(businessDate)}</p>}
        <p className="muted small">
          Оплата пока не подключена — подтверждение создаёт бронь сразу. Слоты удерживаются
          15 минут до подтверждения.
        </p>

        {error && <Alert variant="error">{error}</Alert>}
        {done && (
          <Alert variant="success">
            Бронь подтверждена. Посмотреть её можно в личном кабинете.
          </Alert>
        )}
        {expired && (
          <Alert variant="warning">
            Время удержания истекло — слоты могли освободиться. Вернитесь к выбору слотов.
          </Alert>
        )}
        {active && secondsLeft !== null && (
          <Alert variant="info">
            Холд действует ещё {Math.floor(secondsLeft / 60)}:
            {String(secondsLeft % 60).padStart(2, "0")}
          </Alert>
        )}

        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Корт</th>
                <th>Время</th>
                <th>Цена</th>
                <th>Скидка</th>
                <th>Итого</th>
                <th>Статус</th>
              </tr>
            </thead>
            <tbody>
              {group.bookings.map((row) => (
                <tr key={row.id}>
                  <td>{row.court_name ?? "—"}</td>
                  <td>{formatSlotRange(row.slot_start, row.slot_end)}</td>
                  <td>{formatPrice(row.base_price, currency)}</td>
                  <td>{Number(row.discount_amount) > 0 ? `−${formatPrice(row.discount_amount, currency)}` : "—"}</td>
                  <td>{formatPrice(row.final_price, currency)}</td>
                  <td>
                    <Badge tone={row.status === "confirmed" ? "success" : "warning"}>
                      {BOOKING_STATUS_LABELS[row.status] ?? row.status}
                    </Badge>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>

        <div className="totals">
          <div>
            <span className="muted">Скидка</span>
            <strong>{discount > 0 ? `−${formatPrice(discount, currency)}` : "0.00"}</strong>
          </div>
          <div>
            <span className="muted">Итого</span>
            <strong className="total-value">{formatPrice(total, currency)}</strong>
          </div>
        </div>

        <div className="actions">
          {active && (
            <>
              <button
                type="button"
                className="btn btn-primary"
                onClick={handleConfirm}
                disabled={submitting}
              >
                {submitting ? "Подтверждаем…" : "Подтвердить бронь"}
              </button>
              <button
                type="button"
                className="btn btn-ghost"
                onClick={handleRelease}
                disabled={submitting}
              >
                Освободить слоты
              </button>
            </>
          )}
          {!active && (
            <Link className="btn btn-primary" to="/cabinet">
              Перейти в личный кабинет
            </Link>
          )}
        </div>
      </section>
    </div>
  );
}
