// Типизированные функции API — единственное место, где описаны пути.

import { http } from "./client";
import type {
  AdminBookings,
  AuditEntry,
  AuthEvent,
  AuthUser,
  Booking,
  BookingStatus,
  BulkBookingStatusResponse,
  CancelResponse,
  Court,
  DayAvailability,
  DayOpening,
  GroupResponse,
  HoldResponse,
  MyBookings,
  NotificationCopy,
  NotificationCopyList,
  PriceRule,
  PromoCode,
  TokenPair,
  TelegramRegistrationStart,
  TelegramRegistrationStatus,
  UsersPage,
} from "./types";

/** Собирает query-строку, пропуская пустые значения. */
function qs(params: Record<string, string | number | boolean | undefined | null>): string {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value === undefined || value === null || value === "") continue;
    search.set(key, String(value));
  }
  const result = search.toString();
  return result ? `?${result}` : "";
}

export const api = {
  // --- auth ---------------------------------------------------------
  // ИЗМЕНЕНО: форма ждёт подтверждения через Telegram; раньше POST /register сразу отдавал пару токенов.
  register: (data: {
    email: string;
    password: string;
    first_name: string;
    last_name: string;
  }) => http.request<TelegramRegistrationStart>("/auth/v1/register/telegram/start", { method: "POST", body: data, auth: false }),

  telegramRegistrationStatus: (verification_token: string) =>
    http.request<TelegramRegistrationStatus>("/auth/v1/register/telegram/status", {
      method: "POST",
      body: { verification_token },
      auth: false,
    }),

  login: (data: { email: string; password: string }) =>
    http.request<TokenPair>("/auth/v1/login", { method: "POST", body: data, auth: false }),

  logout: (refresh_token?: string) =>
    http.request<{ ok: boolean }>("/auth/v1/logout", {
      method: "POST",
      body: { refresh_token, all_sessions: false },
    }),

  me: () => http.request<AuthUser>("/auth/v1/users/me"),

  updateProfile: (data: { first_name?: string; last_name?: string; telegram_username?: string | null }) =>
    http.request<AuthUser>("/auth/v1/users/me", { method: "PATCH", body: data }),

  myAuthEvents: (limit = 50) =>
    http.request<AuthEvent[]>(`/auth/v1/users/me/events${qs({ limit })}`),

  // --- public -------------------------------------------------------
  courts: () => http.request<Court[]>("/api/v1/courts", { auth: false }),

  court: (courtId: string) => http.request<Court>(`/api/v1/courts/${courtId}`, { auth: false }),

  availability: (courtId: string, date: string) =>
    http.request<DayAvailability>(
      `/api/v1/courts/${courtId}/slots${qs({ date })}`,
      { auth: false },
    ),

  allAvailability: (date: string) =>
    http.request<DayAvailability[]>(`/api/v1/availability${qs({ date })}`, { auth: false }),

  // --- bookings -----------------------------------------------------
  createHold: (data: {
    court_id: string;
    business_date: string;
    slots: string[];
    promo_code?: string | null;
  }) => http.request<HoldResponse>("/api/v1/bookings/holds", { method: "POST", body: data }),

  confirmHold: (groupId: string) =>
    http.request<GroupResponse>(`/api/v1/bookings/holds/${groupId}/confirm`, { method: "POST" }),

  releaseHold: (groupId: string) =>
    http.request<CancelResponse>(`/api/v1/bookings/holds/${groupId}`, { method: "DELETE" }),

  myBookings: (includePast = false) =>
    http.request<MyBookings>(`/api/v1/bookings/my${qs({ include_past: includePast })}`),

  group: (groupId: string) =>
    http.request<GroupResponse>(`/api/v1/bookings/groups/${groupId}`),

  cancelGroup: (groupId: string, reason?: string) =>
    http.request<CancelResponse>(`/api/v1/bookings/groups/${groupId}/cancel${qs({ reason })}`, {
      method: "POST",
    }),

  cancelBookings: (bookingIds: string[], reason?: string) =>
    http.request<CancelResponse>("/api/v1/bookings/cancel", {
      method: "POST",
      body: { booking_ids: bookingIds, reason },
    }),

  // --- admin: users -------------------------------------------------
  adminUsers: (params: { query?: string; limit?: number; offset?: number } = {}) =>
    http.request<UsersPage>(`/auth/v1/admin/users${qs(params)}`),

  // --- admin: bookings ---------------------------------------------
  adminBookings: (params: {
    date_from?: string;
    date_to?: string;
    court_id?: string;
    status?: string[];
    user_id?: string;
    group_id?: string;
    limit?: number;
    offset?: number;
  }) => {
    const search = new URLSearchParams();
    for (const [key, value] of Object.entries(params)) {
      if (value === undefined || value === null || value === "") continue;
      if (Array.isArray(value)) {
        value.forEach((item) => search.append(key, item));
      } else {
        search.set(key, String(value));
      }
    }
    const suffix = search.toString();
    return http.request<AdminBookings>(`/api/v1/admin/bookings${suffix ? `?${suffix}` : ""}`);
  },

  adminUpdateBooking: (
    bookingId: string,
    values: Partial<{
      admin_note: string | null;
      is_paid: boolean;
      is_confirmed: boolean;
      user_name: string;
      user_email: string;
      status: BookingStatus;
    }>,
  ) => http.request<Booking>(`/api/v1/admin/bookings/${bookingId}`, { method: "PATCH", body: values }),

  adminBulkStatus: (data: { status: "completed" | "no_show" | "no_pay"; date_to?: string }) =>
    http.request<BulkBookingStatusResponse>("/api/v1/admin/bookings/bulk-status", {
      method: "POST",
      body: data,
    }),

  adminResolvePenalty: (bookingId: string) =>
    http.request<Booking>(`/api/v1/admin/bookings/${bookingId}/resolve-penalty`, {
      method: "POST",
    }),

  adminResolveUserPenalties: (userId: string) =>
    http.request<{ resolved_rows: number }>(`/api/v1/admin/users/${userId}/resolve-penalties`, {
      method: "POST",
    }),

  adminBlockSlots: (data: {
    court_id: string;
    business_date: string;
    slots: string[];
    reason?: string;
  }) => http.request<Booking[]>("/api/v1/admin/blocks", { method: "POST", body: data }),

  adminUnblock: (bookingId: string) =>
    http.request<Booking>(`/api/v1/admin/blocks/${bookingId}`, { method: "DELETE" }),

  adminManualBooking: (data: {
    court_id: string;
    business_date: string;
    slots: string[];
    user_id: string;
    user_name?: string;
    user_email?: string;
    promo_code?: string;
    admin_note?: string;
  }) =>
    http.request<Booking[]>("/api/v1/admin/bookings/manual", { method: "POST", body: data }),

  // --- admin: days --------------------------------------------------
  adminDays: (params: { date_from?: string; date_to?: string } = {}) =>
    http.request<{ items: DayOpening[] }>(`/api/v1/admin/days${qs(params)}`),

  adminOpenDay: (date: string) =>
    http.request<DayOpening>(`/api/v1/admin/days/${date}/open`, { method: "POST" }),

  adminCloseDay: (date: string) =>
    http.request<DayOpening>(`/api/v1/admin/days/${date}/close`, { method: "POST" }),

  // --- admin: price rules ------------------------------------------
  adminPriceRules: (courtId?: string) =>
    http.request<PriceRule[]>(`/api/v1/admin/price-rules${qs({ court_id: courtId })}`),

  adminCreatePriceRule: (data: {
    court_id?: string | null;
    weekday: number;
    start_time: string;
    end_time: string;
    price: number;
    currency?: string;
    is_active?: boolean;
  }) => http.request<PriceRule>("/api/v1/admin/price-rules", { method: "POST", body: data }),

  adminDeletePriceRule: (ruleId: string) =>
    http.request<void>(`/api/v1/admin/price-rules/${ruleId}`, { method: "DELETE" }),

  // --- admin: promo codes ------------------------------------------
  adminPromoCodes: () => http.request<PromoCode[]>("/api/v1/admin/promo-codes"),

  adminCreatePromo: (data: {
    code: string;
    description?: string;
    discount_type: "percent" | "fixed";
    discount_value: number;
    max_uses?: number | null;
    is_active?: boolean;
  }) => http.request<PromoCode>("/api/v1/admin/promo-codes", { method: "POST", body: data }),

  adminDeletePromo: (promoId: string) =>
    http.request<void>(`/api/v1/admin/promo-codes/${promoId}`, { method: "DELETE" }),

  // --- admin: notification copies ----------------------------------
  adminNotificationCopies: (
    params: {
      is_read?: boolean;
      event_type?: string;
      kind?: string;
      limit?: number;
      offset?: number;
    } = {},
  ) => http.request<NotificationCopyList>(`/api/v1/admin/notification-copies${qs(params)}`),

  adminNotificationCopy: (copyId: string) =>
    http.request<NotificationCopy>(`/api/v1/admin/notification-copies/${copyId}`),

  adminUpdateNotificationCopy: (copyId: string, isRead: boolean) =>
    http.request<NotificationCopy>(`/api/v1/admin/notification-copies/${copyId}`, {
      method: "PATCH",
      body: { is_read: isRead },
    }),

  // --- admin: audit -------------------------------------------------
  adminAudit: (params: { limit?: number; offset?: number } = {}) =>
    http.request<AuditEntry[]>(`/api/v1/admin/audit${qs(params)}`),
};
