// Страница корта: интерактивные слоты на выбранную дату и создание холда.

import { useCallback, useEffect, useMemo, useState } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";

import { api } from "../api";
import type { Court, DayAvailability, Slot } from "../api/types";
import { useAuth } from "../auth/AuthContext";
import { Alert, Badge, errorText, Loading } from "../components/ui";
import { SlotGrid, SlotLegend } from "../components/SlotGrid";
import {
  addDays,
  clubToday,
  DAY_STATUS_LABELS,
  formatDateTime,
  formatLongDate,
  formatPrice,
} from "../utils/format";

const HORIZON_DAYS = 30;
const MAX_SLOTS = 8;

/** Страница выбора слотов корта. */
export function CourtPage() {
  const { courtId = "" } = useParams();
  const [searchParams, setSearchParams] = useSearchParams();
  const navigate = useNavigate();
  const { user } = useAuth();

  const today = clubToday();
  const maxDate = addDays(today, HORIZON_DAYS);
  const date = searchParams.get("date") || today;

  const [courts, setCourts] = useState<Court[]>([]);
  const [availability, setAvailability] = useState<DayAvailability | null>(null);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [promo, setPromo] = useState("");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  // Список кортов нужен для переключения между ними.
  useEffect(() => {
    api
      .courts()
      .then(setCourts)
      .catch(() => setCourts([]));
  }, []);

  const load = useCallback(async () => {
    if (!courtId) return;
    setLoading(true);
    setError(null);
    try {
      const result = await api.availability(courtId, date);
      setAvailability(result);
      setSelected(new Set());
    } catch (err) {
      setError(errorText(err));
      setAvailability(null);
    } finally {
      setLoading(false);
    }
  }, [courtId, date]);

  useEffect(() => {
    void load();
  }, [load]);

  function setDate(next: string) {
    const safe = next < today ? today : next > maxDate ? maxDate : next;
    setSearchParams({ date: safe });
  }

  function toggleSlot(slot: Slot) {
    setError(null);
    setSelected((current) => {
      const next = new Set(current);
      if (next.has(slot.slot_start)) {
        next.delete(slot.slot_start);
      } else if (next.size >= MAX_SLOTS) {
        setError(`За одну бронь можно выбрать не больше ${MAX_SLOTS} слотов.`);
      } else {
        next.add(slot.slot_start);
      }
      return next;
    });
  }

  const selectedSlots = useMemo(() => {
    if (!availability) return [];
    return availability.slots.filter((slot) => selected.has(slot.slot_start));
  }, [availability, selected]);

  const baseTotal = selectedSlots.reduce((sum, slot) => sum + Number(slot.price), 0);

  async function handleBook() {
    if (!availability) return;
    if (!selected.size) {
      setError("Выберите хотя бы один свободный слот.");
      return;
    }
    if (!user) {
      const next = encodeURIComponent(`/courts/${courtId}?date=${date}`);
      navigate(`/login?next=${next}`);
      return;
    }
    setSubmitting(true);
    setError(null);
    try {
      const hold = await api.createHold({
        court_id: courtId,
        business_date: date,
        slots: Array.from(selected),
        promo_code: promo.trim() || null,
      });
      navigate(`/checkout/${hold.group_id}`);
    } catch (err) {
      setError(errorText(err));
      await load();
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <div className="stack-lg">
      <div className="breadcrumbs">
        <Link to={`/?date=${date}`}>← Все корты</Link>
      </div>

      <section className="card court-head">
        <div>
          <h1>{availability?.court_name ?? "Корт"}</h1>
          {availability && (
            <p className="muted">
              {formatLongDate(availability.business_date)} ·{" "}
              <Badge tone={availability.is_open ? "success" : "warning"}>
                {DAY_STATUS_LABELS[availability.day_status] ?? availability.day_status}
              </Badge>
            </p>
          )}
        </div>

        <div className="court-tabs">
          {courts.map((court) => (
            <Link
              key={court.id}
              className={`court-tab${court.id === courtId ? " active" : ""}`}
              to={`/courts/${court.id}?date=${date}`}
            >
              {court.name}
            </Link>
          ))}
        </div>

        <div className="date-control">
          <button
            type="button"
            className="btn btn-ghost"
            onClick={() => setDate(addDays(date, -1))}
            disabled={date <= today}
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
            onClick={() => setDate(addDays(date, 1))}
            disabled={date >= maxDate}
          >
            →
          </button>
        </div>
      </section>

      {error && <Alert variant="error">{error}</Alert>}

      {availability && !availability.is_open && (
        <Alert variant="warning">
          {availability.day_status === "scheduled" && availability.opens_at
            ? `Этот день ещё не открыт для брони. Откроется ${formatDateTime(availability.opens_at)}.`
            : "Этот день сейчас недоступен для бронирования."}
        </Alert>
      )}

      {loading && <Loading label="Загружаем слоты…" />}

      {!loading && availability && (
        <>
          <div className="between wrap">
            <SlotLegend />
            <span className="muted small">
              Слоты показаны по времени клуба (Asia/Tbilisi, UTC+4)
            </span>
          </div>

          <SlotGrid availability={availability} selected={selected} onToggle={toggleSlot} />

          <section className="checkout-bar card">
            <div>
              <span className="muted small">Выбрано слотов</span>
              <strong className="stat-value">{selected.size}</strong>
            </div>
            <div>
              <span className="muted small">Сумма без скидки</span>
              <strong>{formatPrice(baseTotal, "GEL")}</strong>
            </div>
            <label className="field inline">
              <span>Промокод</span>
              <input
                value={promo}
                onChange={(event) => setPromo(event.target.value)}
                maxLength={50}
                placeholder="PADEL10"
              />
            </label>
            <button
              type="button"
              className="btn btn-primary"
              onClick={handleBook}
              disabled={submitting || selected.size === 0}
            >
              {submitting
                ? "Создаём бронь…"
                : user
                  ? "Забронировать"
                  : "Войти и забронировать"}
            </button>
          </section>
        </>
      )}
    </div>
  );
}
