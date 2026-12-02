// Тонкий клиент API: токены в localStorage, авто-refresh на 401,
// единый формат ошибок. Все запросы идут на тот же origin (nginx/vite proxy).

import type { ErrorBody, TokenPair } from "./types";

const ACCESS_KEY = "padel.access_token";
const REFRESH_KEY = "padel.refresh_token";
const USER_KEY = "padel.user";

/** Ошибка API с HTTP-статусом и телом ответа. */
export class ApiError extends Error {
  status: number;
  details?: unknown;

  constructor(status: number, message: string, details?: unknown) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.details = details;
  }
}

export function getAccessToken(): string | null {
  return localStorage.getItem(ACCESS_KEY);
}

export function getRefreshToken(): string | null {
  return localStorage.getItem(REFRESH_KEY);
}

export function getStoredUser<T>(): T | null {
  const raw = localStorage.getItem(USER_KEY);
  if (!raw) return null;
  try {
    return JSON.parse(raw) as T;
  } catch {
    return null;
  }
}

/** Сохраняет пару токенов и профиль, уведомляет приложение. */
export function saveSession(pair: TokenPair): void {
  localStorage.setItem(ACCESS_KEY, pair.access_token);
  localStorage.setItem(REFRESH_KEY, pair.refresh_token);
  localStorage.setItem(USER_KEY, JSON.stringify(pair.user));
  window.dispatchEvent(new CustomEvent("auth:changed", { detail: pair.user }));
}

/** Полностью очищает сессию (логаут/истёкший refresh). */
export function clearSession(): void {
  localStorage.removeItem(ACCESS_KEY);
  localStorage.removeItem(REFRESH_KEY);
  localStorage.removeItem(USER_KEY);
  window.dispatchEvent(new CustomEvent("auth:changed", { detail: null }));
}

// Одновременные 401 не должны порождать пачку refresh-запросов.
let refreshPromise: Promise<boolean> | null = null;

async function refreshSession(): Promise<boolean> {
  const token = getRefreshToken();
  if (!token) return false;
  if (!refreshPromise) {
    refreshPromise = (async () => {
      try {
        const response = await fetch("/auth/v1/refresh", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ refresh_token: token }),
        });
        if (!response.ok) return false;
        const pair = (await response.json()) as TokenPair;
        saveSession(pair);
        return true;
      } catch {
        return false;
      } finally {
        refreshPromise = null;
      }
    })();
  }
  return refreshPromise;
}

interface RequestOptions {
  method?: string;
  body?: unknown;
  auth?: boolean;
  retry?: boolean;
  idempotencyKey?: string;
}

/** Генерирует ключ идемпотентности для mutating-запроса. */
function newIdempotencyKey(): string {
  if (typeof crypto !== "undefined" && "randomUUID" in crypto) {
    return crypto.randomUUID();
  }
  return `${Date.now()}-${Math.random().toString(16).slice(2)}`;
}

async function parseError(response: Response): Promise<ApiError> {
  let message = `Ошибка запроса (${response.status})`;
  let details: unknown;
  try {
    const data = (await response.json()) as ErrorBody;
    const raw = data.message ?? data.detail;
    if (raw) message = String(raw);
    details = data.details ?? data;
  } catch {
    // Тело не JSON — оставляем сообщение по статусу.
  }
  return new ApiError(response.status, message, details);
}

/**
 * Выполняет запрос и при 401 один раз пробует обновить токен.
 * `auth: false` — публичные запросы без заголовка Authorization.
 */
async function request<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const { method = "GET", body, auth = true, retry = true } = options;
  // Ключ создаётся один раз на логический запрос и сохраняется при повторе
  // после refresh токена, поэтому повтор не запускает операцию заново.
  const idempotencyKey =
    options.idempotencyKey ??
    (method !== "GET" && method !== "HEAD" ? newIdempotencyKey() : undefined);
  const headers: Record<string, string> = {};
  if (body !== undefined) headers["Content-Type"] = "application/json";
  if (idempotencyKey) headers["Idempotency-Key"] = idempotencyKey;
  if (auth) {
    const token = getAccessToken();
    if (token) headers["Authorization"] = `Bearer ${token}`;
  }

  const response = await fetch(path, {
    method,
    headers,
    body: body !== undefined ? JSON.stringify(body) : undefined,
  });

  if (response.status === 401 && auth && retry && getRefreshToken()) {
    const refreshed = await refreshSession();
    if (refreshed) {
      return request<T>(path, { ...options, retry: false, idempotencyKey });
    }
    clearSession();
  }

  if (!response.ok) {
    throw await parseError(response);
  }
  if (response.status === 204) {
    return undefined as T;
  }
  return (await response.json()) as T;
}

export const http = { request };
