// Страница входа и регистрации (одна форма, переключатель режима).

import { useEffect, useState, type FormEvent } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";

import { useAuth } from "../auth/AuthContext";
import { Alert, errorText } from "../components/ui";
import { api } from "../api";
import type { TelegramRegistrationStart } from "../api/types";

type Mode = "login" | "register";

/** Форма авторизации/регистрации. */
export function LoginPage() {
  const { login, register } = useAuth();
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const next = searchParams.get("next") || "/";

  const [mode, setMode] = useState<Mode>("login");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [firstName, setFirstName] = useState("");
  const [lastName, setLastName] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [telegramRegistration, setTelegramRegistration] = useState<TelegramRegistrationStart | null>(null);
  const [submitting, setSubmitting] = useState(false);

  useEffect(() => {
    if (!telegramRegistration) return;
    let cancelled = false;
    let timer = 0;
    // Периодически проверяем только статус заявки; сессия выдаётся после обычного входа.
    const checkStatus = async () => {
      try {
        const result = await api.telegramRegistrationStatus(telegramRegistration.verification_token);
        if (cancelled) return;
        if (result.status === "confirmed") {
          setTelegramRegistration(null);
          setError(null);
          setNotice("Telegram подтверждён, аккаунт создан. Теперь войдите с указанными email и паролем.");
          setMode("login");
          return;
        }
        if (result.status === "expired" || result.status === "invalid") {
          setError("Ссылка Telegram истекла или недействительна. Начните регистрацию заново.");
          setTelegramRegistration(null);
          return;
        }
        timer = window.setTimeout(checkStatus, 2500);
      } catch (err) {
        if (!cancelled) {
          setError(errorText(err));
          timer = window.setTimeout(checkStatus, 5000);
        }
      }
    };
    void checkStatus();
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [telegramRegistration]);

  /** Обрабатывает вход либо создаёт заявку на регистрацию через Telegram. */
  async function handleSubmit(event: FormEvent) {
    event.preventDefault();
    setError(null);
    setSubmitting(true);
    try {
      if (mode === "login") {
        await login(email.trim(), password);
      } else {
        const pending = await register({
          email: email.trim(),
          password,
          first_name: firstName.trim(),
          last_name: lastName.trim(),
        });
        setTelegramRegistration(pending);
        setNotice(null);
        return;
      }
      navigate(next, { replace: true });
    } catch (err) {
      setError(errorText(err));
    } finally {
      setSubmitting(false);
    }
  }

  /** Переключает режим и сбрасывает состояние незавершённой регистрации. */
  function switchMode(nextMode: Mode) {
    setMode(nextMode);
    setError(null);
    setNotice(null);
    setTelegramRegistration(null);
  }

  return (
    <div className="auth-page">
      <div className="auth-card card">
        <h1>{mode === "login" ? "Вход в клуб" : "Регистрация"}</h1>
        <p className="muted">
          {mode === "login"
            ? "Войдите, чтобы бронировать корты и управлять своими бронями."
            : "Создайте аккаунт и подтвердите Telegram через бота клуба."}
        </p>

        <div className="auth-switch">
          <button
            type="button"
            className={mode === "login" ? "active" : ""}
            onClick={() => switchMode("login")}
          >
            Вход
          </button>
          <button
            type="button"
            className={mode === "register" ? "active" : ""}
            onClick={() => switchMode("register")}
          >
            Регистрация
          </button>
        </div>

        {error && <Alert variant="error">{error}</Alert>}
        {notice && <Alert variant="success">{notice}</Alert>}

        <form onSubmit={handleSubmit} className="stack">
          {mode === "register" && (
            <div className="form-row">
              <label className="field">
                <span>Имя</span>
                <input
                  value={firstName}
                  onChange={(event) => setFirstName(event.target.value)}
                  required
                  minLength={1}
                  maxLength={100}
                  disabled={!!telegramRegistration}
                  autoComplete="given-name"
                />
              </label>
              <label className="field">
                <span>Фамилия</span>
                <input
                  value={lastName}
                  onChange={(event) => setLastName(event.target.value)}
                  required
                  minLength={1}
                  maxLength={100}
                  disabled={!!telegramRegistration}
                  autoComplete="family-name"
                />
              </label>
            </div>
          )}

          <label className="field">
            <span>Email</span>
            <input
              type="email"
              value={email}
              onChange={(event) => setEmail(event.target.value)}
              required
              autoComplete="email"
              placeholder="you@example.com"
              disabled={mode === "register" && !!telegramRegistration}
            />
          </label>

          <label className="field">
            <span>Пароль</span>
            <input
              type="password"
              value={password}
              onChange={(event) => setPassword(event.target.value)}
              required
              minLength={8}
              maxLength={128}
              autoComplete={mode === "login" ? "current-password" : "new-password"}
              disabled={mode === "register" && !!telegramRegistration}
            />
            {mode === "register" && (
              <small className="muted">
                Минимум 8 символов, латиница, хотя бы одна буква и одна цифра.
              </small>
            )}
          </label>

          {mode === "register" && telegramRegistration && (
            <Alert variant="info">
              Откройте бота и нажмите Start, чтобы подтвердить Telegram. Ссылка действует 15 минут.
              <p><a href={telegramRegistration.telegram_url} target="_blank" rel="noreferrer">Открыть Telegram для подтверждения</a></p>
            </Alert>
          )}

          <button type="submit" className="btn btn-primary btn-block" disabled={submitting || (mode === "register" && !!telegramRegistration)}>
            {submitting ? "Пожалуйста, подождите…" : mode === "login" ? "Войти" : telegramRegistration ? "Ожидаем Telegram" : "Продолжить в Telegram"}
          </button>
        </form>

        <p className="muted small">
          Смотреть слоты можно и без входа. Бронирование доступно только после авторизации.{" "}
          <Link to="/">На главную</Link>
        </p>
      </div>
    </div>
  );
}
