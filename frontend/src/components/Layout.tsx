// Общий каркас: шапка с навигацией, контент, подвал.

import { Link, NavLink, Outlet, useNavigate } from "react-router-dom";

import { useAuth } from "../auth/AuthContext";

/** Верхнеуровневый layout приложения. */
export function Layout() {
  const { user, logout } = useAuth();
  const navigate = useNavigate();

  async function handleLogout() {
    await logout();
    navigate("/");
  }

  return (
    <div className="app-shell">
      <header className="app-header">
        <div className="container header-inner">
          <Link to="/" className="brand">
            <span className="brand-mark">P</span>
            <span>
              Padel Club
              <small>Тбилиси</small>
            </span>
          </Link>

          <nav className="nav">
            <NavLink to="/" end>
              Главная
            </NavLink>
            {user && <NavLink to="/cabinet">Мои брони</NavLink>}
            {user?.role === "admin" && <NavLink to="/admin">Админка</NavLink>}
          </nav>

          <div className="header-actions">
            {user ? (
              <>
                <span className="user-chip" title={user.email}>
                  {user.first_name} {user.last_name}
                  {user.role === "admin" && <em>админ</em>}
                </span>
                <button type="button" className="btn btn-ghost btn-sm" onClick={handleLogout}>
                  Выйти
                </button>
              </>
            ) : (
              <Link className="btn btn-primary btn-sm" to="/login">
                Войти
              </Link>
            )}
          </div>
        </div>
      </header>

      <main className="container main">
        <Outlet />
      </main>

      <footer className="app-footer">
        <div className="container">
          Padel Club · рабочий день 08:00–01:00 · бронирование на 30 дней вперёд
        </div>
      </footer>
    </div>
  );
}
