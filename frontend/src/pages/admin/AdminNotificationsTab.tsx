// Админ: архив копий уведомлений из отдельной notification-БД.

import { useCallback, useEffect, useState } from "react";

import { api } from "../../api";
import type { NotificationCopy } from "../../api/types";
import { Alert, Badge, EmptyState, errorText, Loading } from "../../components/ui";
import { formatDateTime } from "../../utils/format";

const EVENT_LABELS: Record<string, string> = {
  booking_confirmed: "Бронь подтверждена",
  booking_cancelled: "Бронь отменена",
  booking_failed: "Ошибка брони",
  booking_status_changed: "Статус брони изменён",
  booking_hold_expired: "Холд истёк",
  user_registered: "Регистрация",
};

const EVENT_OPTIONS = [
  { value: "", label: "Все события" },
  ...Object.entries(EVENT_LABELS).map(([value, label]) => ({ value, label })),
];

const KIND_OPTIONS = [
  { value: "", label: "Все копии" },
  { value: "event", label: "Уведомления" },
  { value: "delivery_error", label: "Ошибки доставки" },
];

/** Вкладка «Уведомления». */
export function AdminNotificationsTab() {
  const [items, setItems] = useState<NotificationCopy[]>([]);
  const [total, setTotal] = useState(0);
  const [unread, setUnread] = useState(0);
  const [offset, setOffset] = useState(0);
  const [readFilter, setReadFilter] = useState<"" | "unread" | "read">("");
  const [eventType, setEventType] = useState("");
  const [kind, setKind] = useState("");
  const [selected, setSelected] = useState<NotificationCopy | null>(null);
  const [loading, setLoading] = useState(false);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [reloadKey, setReloadKey] = useState(0);

  const limit = 50;

  // Список копий с фильтрами и пагинацией.
  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setError(null);
    api
      .adminNotificationCopies({
        is_read: readFilter === "" ? undefined : readFilter === "read",
        event_type: eventType || undefined,
        kind: kind || undefined,
        limit,
        offset,
      })
      .then((page) => {
        if (cancelled) return;
        setItems(page.items);
        setTotal(page.total);
        setUnread(page.unread);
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
  }, [readFilter, eventType, kind, offset, reloadKey]);

  const changeReadFilter = (value: "" | "unread" | "read") => {
    setReadFilter(value);
    setOffset(0);
  };

  const changeEventType = (value: string) => {
    setEventType(value);
    setOffset(0);
  };

  const changeKind = (value: string) => {
    setKind(value);
    setOffset(0);
  };

  const openCopy = useCallback(async (item: NotificationCopy) => {
    setBusyId(item.id);
    setError(null);
    setMessage(null);
    try {
      // Детальный эндпоинт отдаёт полный текст; при открытии сразу
      // помечаем копию прочитанной, чтобы счётчик был актуальным.
      let detail = await api.adminNotificationCopy(item.id);
      if (!detail.is_read) {
        detail = await api.adminUpdateNotificationCopy(detail.id, true);
        setReloadKey((key) => key + 1);
      }
      setSelected(detail);
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusyId(null);
    }
  }, []);

  const toggleRead = useCallback(async (item: NotificationCopy) => {
    setBusyId(item.id);
    setError(null);
    setMessage(null);
    try {
      const updated = await api.adminUpdateNotificationCopy(item.id, !item.is_read);
      setItems((current) =>
        current.map((row) => (row.id === updated.id ? updated : row)),
      );
      setSelected((current) => (current?.id === updated.id ? updated : current));
      setUnread((current) => Math.max(0, current + (updated.is_read ? -1 : 1)));
      setMessage(updated.is_read ? "Копия отмечена прочитанной." : "Копия возвращена в непрочитанные.");
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusyId(null);
    }
  }, []);

  return (
    <section className="card stack">
      {error && <Alert variant="error">{error}</Alert>}
      {message && <Alert variant="success">{message}</Alert>}

      <div className="between wrap">
        <div>
          <h2>Копии уведомлений</h2>
          <p className="muted small">
            Пользователь получает письмо или Telegram-сообщение, а копия каждого события
            и ошибки доставки сохраняется здесь. Непрочитанных: <strong>{unread}</strong>.
          </p>
        </div>
        <div className="filters compact">
          <label className="field">
            <span>Прочтение</span>
            <select
              value={readFilter}
              onChange={(e) => changeReadFilter(e.target.value as "" | "unread" | "read")}
            >
              <option value="">Все</option>
              <option value="unread">Непрочитанные</option>
              <option value="read">Прочитанные</option>
            </select>
          </label>
          <label className="field">
            <span>Событие</span>
            <select value={eventType} onChange={(e) => changeEventType(e.target.value)}>
              {EVENT_OPTIONS.map((option) => (
                <option key={option.value} value={option.value}>
                  {option.label}
                </option>
              ))}
            </select>
          </label>
          <label className="field">
            <span>Тип копии</span>
            <select value={kind} onChange={(e) => changeKind(e.target.value)}>
              {KIND_OPTIONS.map((option) => (
                <option key={option.value} value={option.value}>
                  {option.label}
                </option>
              ))}
            </select>
          </label>
        </div>
      </div>

      {loading && <Loading />}
      {!loading && items.length === 0 && (
        <EmptyState
          title="Копий пока нет"
          hint="Они появятся после первого уведомления или ошибки доставки."
        />
      )}

      {!loading && items.length > 0 && (
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Дата</th>
                <th>Событие</th>
                <th>Тема</th>
                <th>Получатели</th>
                <th>Статус</th>
                <th>Действия</th>
              </tr>
            </thead>
            <tbody>
              {items.map((item) => (
                <tr key={item.id}>
                  <td>{formatDateTime(item.created_at)}</td>
                  <td>
                    {EVENT_LABELS[item.event_type] ?? item.event_type}
                    <small className="muted block">{item.event_type}</small>
                  </td>
                  <td>
                    {item.subject}
                    {item.kind === "delivery_error" && (
                      <Badge tone="danger">ошибка</Badge>
                    )}
                  </td>
                  <td>
                    {item.recipients && item.recipients.length > 0
                      ? item.recipients
                          .map((recipient) => `${recipient.channel}: ${recipient.recipient}`)
                          .join(", ")
                      : "—"}
                  </td>
                  <td>
                    <Badge tone={item.is_read ? "neutral" : "warning"}>
                      {item.is_read ? "прочитано" : "новое"}
                    </Badge>
                  </td>
                  <td>
                    <div className="row-actions">
                      <button
                        type="button"
                        className="btn btn-ghost btn-xs"
                        disabled={busyId === item.id}
                        onClick={() => openCopy(item)}
                      >
                        Открыть
                      </button>
                      <button
                        type="button"
                        className="btn btn-ghost btn-xs"
                        disabled={busyId === item.id}
                        onClick={() => toggleRead(item)}
                      >
                        {item.is_read ? "Вернуть в новые" : "Прочитано"}
                      </button>
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {total > limit && (
        <div className="between wrap">
          <span className="muted small">
            Показано {offset + 1}–{Math.min(offset + limit, total)} из {total}
          </span>
          <div className="actions-inline">
            <button
              type="button"
              className="btn btn-ghost btn-xs"
              disabled={offset === 0 || loading}
              onClick={() => setOffset(Math.max(0, offset - limit))}
            >
              Назад
            </button>
            <button
              type="button"
              className="btn btn-ghost btn-xs"
              disabled={offset + limit >= total || loading}
              onClick={() => setOffset(offset + limit)}
            >
              Вперёд
            </button>
          </div>
        </div>
      )}

      {selected && (
        <div className="notification-detail">
          <div className="between wrap">
            <div>
              <h3>{selected.subject}</h3>
              <p className="muted small">
                {EVENT_LABELS[selected.event_type] ?? selected.event_type} ·{" "}
                {formatDateTime(selected.created_at)} · {selected.kind}
              </p>
            </div>
            <div className="actions-inline">
              <button
                type="button"
                className="btn btn-ghost btn-xs"
                disabled={busyId === selected.id}
                onClick={() => toggleRead(selected)}
              >
                {selected.is_read ? "Вернуть в новые" : "Прочитано"}
              </button>
              <button
                type="button"
                className="btn btn-ghost btn-xs"
                onClick={() => setSelected(null)}
              >
                Закрыть
              </button>
            </div>
          </div>
          {selected.recipients && selected.recipients.length > 0 && (
            <p className="small">
              <strong>Получатели:</strong>{" "}
              {selected.recipients
                .map((recipient) => `${recipient.channel}: ${recipient.recipient}`)
                .join(", ")}
            </p>
          )}
          <pre className="notification-body">{selected.text_body}</pre>
          {selected.payload && (
            <details>
              <summary>Payload события</summary>
              <code className="payload">{JSON.stringify(selected.payload, null, 2)}</code>
            </details>
          )}
        </div>
      )}
    </section>
  );
}
