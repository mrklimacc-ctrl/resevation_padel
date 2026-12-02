// Мелкие переиспользуемые компоненты интерфейса.

import type { ReactNode } from "react";

/** Цветной блок сообщения. */
export function Alert({
  variant = "info",
  children,
}: {
  variant?: "info" | "error" | "success" | "warning";
  children: ReactNode;
}) {
  return <div className={`alert alert-${variant}`}>{children}</div>;
}

/** Индикатор загрузки. */
export function Loading({ label = "Загрузка…" }: { label?: string }) {
  return (
    <div className="page-loading">
      <span className="spinner" />
      {label}
    </div>
  );
}

/** Пустое состояние списка. */
export function EmptyState({ title, hint }: { title: string; hint?: string }) {
  return (
    <div className="empty-state">
      <strong>{title}</strong>
      {hint && <span>{hint}</span>}
    </div>
  );
}

/** Небольшой цветной бейдж статуса. */
export function Badge({ tone = "neutral", children }: { tone?: string; children: ReactNode }) {
  return <span className={`badge badge-${tone}`}>{children}</span>;
}

/** Превращает ошибку в текст для пользователя. */
export function errorText(error: unknown): string {
  if (error instanceof Error) return error.message;
  return "Неизвестная ошибка";
}
