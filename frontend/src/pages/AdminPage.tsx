// Админ-панель: вкладки с управлением бронями, днями, тарифами и промокодами.

import { useState } from "react";

import { AdminAuditTab } from "./admin/AdminAuditTab";
import { AdminBookingsTab } from "./admin/AdminBookingsTab";
import { AdminDaysTab } from "./admin/AdminDaysTab";
import { AdminNotificationsTab } from "./admin/AdminNotificationsTab";
import { AdminPricesTab } from "./admin/AdminPricesTab";
import { AdminPromosTab } from "./admin/AdminPromosTab";

type TabId = "bookings" | "days" | "prices" | "promos" | "notifications" | "audit";

const TABS: Array<{ id: TabId; label: string }> = [
  { id: "bookings", label: "Брони" },
  { id: "days", label: "Дни" },
  { id: "prices", label: "Тарифы" },
  { id: "promos", label: "Промокоды" },
  { id: "notifications", label: "Уведомления" },
  { id: "audit", label: "Аудит" },
];

/** Контейнер админ-панели. */
export function AdminPage() {
  const [tab, setTab] = useState<TabId>("bookings");

  return (
    <div className="stack-lg">
      <section className="card">
        <p className="eyebrow">Администрирование</p>
        <h1>Панель клуба</h1>
        <p className="muted">
          Брони, открытие дней, блокировка слотов, тарифы, промокоды и архив
          уведомлений. Все действия записываются в журнал аудита.
        </p>
        <div className="tabs">
          {TABS.map((item) => (
            <button
              key={item.id}
              type="button"
              className={`tab${tab === item.id ? " active" : ""}`}
              onClick={() => setTab(item.id)}
            >
              {item.label}
            </button>
          ))}
        </div>
      </section>

      {tab === "bookings" && <AdminBookingsTab />}
      {tab === "days" && <AdminDaysTab />}
      {tab === "prices" && <AdminPricesTab />}
      {tab === "promos" && <AdminPromosTab />}
      {tab === "notifications" && <AdminNotificationsTab />}
      {tab === "audit" && <AdminAuditTab />}
    </div>
  );
}
