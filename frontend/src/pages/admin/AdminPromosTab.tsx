// Админ: промокоды (процент или фиксированная скидка).

import { useCallback, useEffect, useState, type FormEvent } from "react";

import { api } from "../../api";
import type { PromoCode } from "../../api/types";
import { Alert, Badge, EmptyState, errorText, Loading } from "../../components/ui";
import { formatPrice } from "../../utils/format";

/** Вкладка «Промокоды». */
export function AdminPromosTab() {
  const [promos, setPromos] = useState<PromoCode[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const [code, setCode] = useState("");
  const [discountType, setDiscountType] = useState<"percent" | "fixed">("percent");
  const [value, setValue] = useState("10");
  const [maxUses, setMaxUses] = useState("");
  const [description, setDescription] = useState("");

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      setPromos(await api.adminPromoCodes());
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
      await api.adminCreatePromo({
        code: code.trim().toUpperCase(),
        description: description.trim() || undefined,
        discount_type: discountType,
        discount_value: Number(value),
        max_uses: maxUses ? Number(maxUses) : null,
        is_active: true,
      });
      setMessage("Промокод создан.");
      setCode("");
      setDescription("");
      setMaxUses("");
      await load();
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy(false);
    }
  }

  async function handleDelete(promoId: string) {
    if (!window.confirm("Удалить промокод?")) return;
    setBusy(true);
    setError(null);
    setMessage(null);
    try {
      await api.adminDeletePromo(promoId);
      setMessage("Промокод удалён.");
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
        <h2>Новый промокод</h2>
        {error && <Alert variant="error">{error}</Alert>}
        {message && <Alert variant="success">{message}</Alert>}
        <form onSubmit={handleCreate} className="filters">
          <label className="field">
            <span>Код</span>
            <input
              value={code}
              onChange={(e) => setCode(e.target.value)}
              required
              maxLength={50}
              placeholder="PADEL10"
            />
          </label>
          <label className="field">
            <span>Тип скидки</span>
            <select
              value={discountType}
              onChange={(e) => setDiscountType(e.target.value as "percent" | "fixed")}
            >
              <option value="percent">Процент</option>
              <option value="fixed">Фиксированная сумма</option>
            </select>
          </label>
          <label className="field">
            <span>Значение</span>
            <input
              type="number"
              min="0.01"
              step="0.01"
              value={value}
              onChange={(e) => setValue(e.target.value)}
              required
            />
          </label>
          <label className="field">
            <span>Лимит использований</span>
            <input
              type="number"
              min="1"
              step="1"
              value={maxUses}
              onChange={(e) => setMaxUses(e.target.value)}
              placeholder="без лимита"
            />
          </label>
          <label className="field grow">
            <span>Описание</span>
            <input value={description} onChange={(e) => setDescription(e.target.value)} />
          </label>
          <button type="submit" className="btn btn-primary" disabled={busy}>
            Создать
          </button>
        </form>
      </section>

      <section className="card">
        <h2>Промокоды</h2>
        {loading && <Loading />}
        {!loading && promos.length === 0 && <EmptyState title="Промокодов нет" />}
        {!loading && promos.length > 0 && (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Код</th>
                  <th>Скидка</th>
                  <th>Использовано</th>
                  <th>Период</th>
                  <th>Статус</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {promos.map((promo) => (
                  <tr key={promo.id}>
                    <td>
                      <strong>{promo.code}</strong>
                      {promo.description && (
                        <small className="muted block">{promo.description}</small>
                      )}
                    </td>
                    <td>
                      {promo.discount_type === "percent"
                        ? `${Number(promo.discount_value)}%`
                        : formatPrice(promo.discount_value, "GEL")}
                    </td>
                    <td>
                      {promo.used_count}
                      {promo.max_uses ? ` / ${promo.max_uses}` : ""}
                    </td>
                    <td>
                      {promo.valid_from || promo.valid_to
                        ? `${promo.valid_from ?? "…"} — ${promo.valid_to ?? "…"}`
                        : "без ограничений"}
                    </td>
                    <td>
                      <Badge tone={promo.is_active ? "success" : "neutral"}>
                        {promo.is_active ? "активен" : "выключен"}
                      </Badge>
                    </td>
                    <td>
                      <button
                        type="button"
                        className="btn btn-ghost btn-xs"
                        disabled={busy}
                        onClick={() => handleDelete(promo.id)}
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
