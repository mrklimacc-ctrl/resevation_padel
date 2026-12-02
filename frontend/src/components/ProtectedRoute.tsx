// Защита маршрутов: требуется вход, для админки — роль admin.

import type { ReactNode } from "react";
import { Navigate, useLocation } from "react-router-dom";

import { useAuth } from "../auth/AuthContext";

interface ProtectedRouteProps {
  children: ReactNode;
  adminOnly?: boolean;
}

/** Обёртка защищённого маршрута. */
export function ProtectedRoute({ children, adminOnly = false }: ProtectedRouteProps) {
  const { user, loading } = useAuth();
  const location = useLocation();

  if (loading) {
    return <div className="page-loading">Проверяем сессию…</div>;
  }
  if (!user) {
    const next = encodeURIComponent(`${location.pathname}${location.search}`);
    return <Navigate to={`/login?next=${next}`} replace />;
  }
  if (adminOnly && user.role !== "admin") {
    return (
      <div className="alert alert-error">
        Эта страница доступна только администраторам клуба.
      </div>
    );
  }
  return <>{children}</>;
}
