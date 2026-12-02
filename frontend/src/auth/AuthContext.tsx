// Контекст авторизации: профиль, вход, регистрация, выход.
// Токены живут в localStorage (клиент SPA), профиль кэшируется там же.

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from "react";

import { api } from "../api";
import {
  clearSession,
  getAccessToken,
  getRefreshToken,
  getStoredUser,
  saveSession,
} from "../api/client";
import type { AuthUser, TelegramRegistrationStart } from "../api/types";

interface AuthContextValue {
  user: AuthUser | null;
  loading: boolean;
  login: (email: string, password: string) => Promise<void>;
  register: (data: {
    email: string;
    password: string;
    first_name: string;
    last_name: string;
  }) => Promise<TelegramRegistrationStart>;
  logout: () => Promise<void>;
}

const AuthContext = createContext<AuthContextValue | null>(null);

/** Провайдер авторизации для всего приложения. */
export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<AuthUser | null>(() => getStoredUser<AuthUser>());
  const [loading, setLoading] = useState(true);

  // Проверяем сохранённую сессию при старте: профиль мог измениться,
  // а токен — истечь (тогда клиент сам попробует refresh).
  useEffect(() => {
    let cancelled = false;
    async function bootstrap() {
      if (!getAccessToken()) {
        setLoading(false);
        return;
      }
      try {
        const profile = await api.me();
        if (!cancelled) setUser(profile);
      } catch {
        if (!cancelled) {
          clearSession();
          setUser(null);
        }
      } finally {
        if (!cancelled) setLoading(false);
      }
    }
    void bootstrap();
    return () => {
      cancelled = true;
    };
  }, []);

  // Реагируем на авто-refresh/принудительный логаут из клиента API.
  useEffect(() => {
    function onChange(event: Event) {
      const detail = (event as CustomEvent<AuthUser | null>).detail;
      setUser(detail ?? getStoredUser<AuthUser>());
    }
    window.addEventListener("auth:changed", onChange);
    return () => window.removeEventListener("auth:changed", onChange);
  }, []);

  const login = useCallback(async (email: string, password: string) => {
    const pair = await api.login({ email, password });
    saveSession(pair);
    setUser(pair.user);
  }, []);

  const register = useCallback(
    async (data: {
      email: string;
      password: string;
      first_name: string;
      last_name: string;
    }) => {
      // ИЗМЕНЕНО: регистрация ждёт подтверждения Telegram и пока не создаёт сессию.
      // Раньше здесь вызывался api.register, затем saveSession(pair) и setUser(pair.user).
      return api.register(data);
    },
    [],
  );

  const logout = useCallback(async () => {
    try {
      await api.logout(getRefreshToken() ?? undefined);
    } catch {
      // Даже если сервер недоступен, локальную сессию очищаем.
    } finally {
      clearSession();
      setUser(null);
    }
  }, []);

  const value = useMemo(
    () => ({ user, loading, login, register, logout }),
    [user, loading, login, register, logout],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

/** Доступ к контексту авторизации. */
export function useAuth(): AuthContextValue {
  const context = useContext(AuthContext);
  if (!context) throw new Error("useAuth должен использоваться внутри AuthProvider");
  return context;
}
