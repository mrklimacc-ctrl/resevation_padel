// Админ: тарифные правила (день недели + интервал времени + цена).

import { useCallback, useEffect, useState, type FormEvent } from "react";

import { api } from "../../api";
import type { Court, PriceRule } from "../../api/types";
import { Alert, Badge, EmptyState, errorText, Loading } from "../../components/ui";
import { formatPrice, weekdayName } from "../../utils/format";

/** Вкладка «Тарифы». */
export function AdminPricesTab() {
  const [courts, setCourts] = useState<Court[]>([]);
  const [rules, setRules] = useState<PriceRule[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const [courtId, setCourtId] = useState("");
  const [weekday, setWeekday] = useState(0);
  const [startTime, setStartTime] = useState("08:00");
  const [endTime, setEndTime] = useState("17:00");
  const [price, setPrice] = useState("50");

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [courtList, ruleList] = await Promise.all([
        api.courts(),
        api.adminPriceRules(),
      ]);
      setCourts(courtList);
      setRules(ruleList);
    } catch (err) {
      setError(errorText(err));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  async function handleCreate(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    setMessage(null);
    try {
      await api.adminCreatePriceRule({
        court_id: courtId || null,
        weekday,
        start_time: startTime,
        end_time: endTime,
        price: Number(price),
        currency: "GEL",
        is_active: true,
      });
      setMessage("Тариф создан.");
      await load();
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy(false);
    }
  }

  async function handleDelete(ruleId: string) {
    if (!window.confirm("Удалить тариф?")) return;
    setBusy(true);
    setError(null);
    setMessage(null);
    try {
      await api.adminDeletePriceRule(ruleId);
      setMessage("Тариф удалён.");
      await load();
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="stack-lg">
      <section className="card">
        <h2>Новый тариф</h2>
        {error && <Alert variant="error">{error}</Alert>}
        {message && <Alert variant="success">{message}</Alert>}
        <form onSubmit={handleCreate} className="filters">
          <label className="field">
            <span>Корт</span>
            <select value={courtId} onChange={(e) => setCourtId(e.target.value)}>
              <option value="">Все корты</option>
              {courts.map((court) => (
                <option key={court.id} value={court.id}>
                  {court.name}
                </option>
              ))}
            </select>
          </label>
          <label className="field">
            <span>День недели</span>
            <select value={weekday} onChange={(e) => setWeekday(Number(e.target.value))}>
              {[0, 1, 2, 3, 4, 5, 6].map((index) => (
                <option key={index} value={index}>
                  {weekdayName(index)}
                </option>
              ))}
            </select>
          </label>
          <label className="field">
            <span>С</span>
            <input type="time" value={startTime} onChange={(e) => setStartTime(e.target.value)} required />
          </label>
          <label className="field">
            <span>По</span>
            <input type="time" value={endTime} onChange={(e) => setEndTime(e.target.value)} required />
          </label>
          <label className="field">
            <span>Цена, GEL</span>
            <input
              type="number"
              min="0"
              step="0.01"
              value={price}
              onChange={(e) => setPrice(e.target.value)}
              required
            />
          </label>
          <button type="submit" className="btn btn-primary" disabled={busy}>
            Создать тариф
          </button>
        </form>
        <p className="muted small">
          Тариф без корта действует на все корты. Более конкретный тариф (с кортом) имеет
          приоритет. Ночной интервал 00:00–08:00 относится к предыдущему рабочему дню.
        </p>
      </section>

      <section className="card">
        <h2>Действующие тарифы</h2>
        {loading && <Loading />}
        {!loading && rules.length === 0 && <EmptyState title="Тарифов пока нет" />}
        {!loading && rules.length > 0 && (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Корт</th>
                  <th>День</th>
                  <th>Интервал</th>
                  <th>Цена</th>
                  <th>Статус</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {rules.map((rule) => (
                  <tr key={rule.id}>
                    <td>
                      {rule.court_id
                        ? courts.find((court) => court.id === rule.court_id)?.name ?? "корт"
                        : "Все корты"}
                    </td>
                    <td>{weekdayName(rule.weekday)}</td>
                    <td>
                      {rule.start_time.slice(0, 5)}–{rule.end_time.slice(0, 5)}
                    </td>
                    <td>{formatPrice(rule.price, rule.currency)}</td>
                    <td>
                      <Badge tone={rule.is_active ? "success" : "neutral"}>
                        {rule.is_active ? "активен" : "выключен"}
                      </Badge>
                    </td>
                    <td>
                      <button
                        type="button"
                        className="btn btn-ghost btn-xs"
                        disabled={busy}
                        onClick={() => handleDelete(rule.id)}
                      >
                        Удалить
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  );
}
