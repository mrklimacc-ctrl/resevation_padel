// Админ: журнал действий.

import { useEffect, useState } from "react";

import { api } from "../../api";
import type { AuditEntry } from "../../api/types";
import { Alert, EmptyState, errorText, Loading } from "../../components/ui";
import { formatDateTime } from "../../utils/format";

/** Вкладка «Аудит». */
export function AdminAuditTab() {
  const [entries, setEntries] = useState<AuditEntry[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    api
      .adminAudit({ limit: 200 })
      .then((result) => {
        if (!cancelled) setEntries(result);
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
  }, []);

  return (
    <section className="card">
      <h2>Журнал действий</h2>
      {error && <Alert variant="error">{error}</Alert>}
      {loading && <Loading />}
      {!loading && entries.length === 0 && <EmptyState title="Записей пока нет" />}
      {!loading && entries.length > 0 && (
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Дата и время</th>
                <th>Кто</th>
                <th>Действие</th>
                <th>Объект</th>
                <th>Данные</th>
              </tr>
            </thead>
            <tbody>
              {entries.map((entry) => (
                <tr key={entry.id}>
                  <td>{formatDateTime(entry.created_at)}</td>
                  <td>
                    {entry.actor_email ?? "—"}
                    {entry.actor_role && <small className="muted block">{entry.actor_role}</small>}
                  </td>
                  <td>{entry.action}</td>
                  <td>
                    {entry.entity_type}
                    {entry.entity_id && <small className="muted block">{entry.entity_id}</small>}
                  </td>
                  <td>
                    <code className="payload">
                      {entry.payload ? JSON.stringify(entry.payload) : "—"}
                    </code>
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
