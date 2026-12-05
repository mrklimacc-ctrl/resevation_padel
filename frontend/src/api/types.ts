// Типы ответов API. Денежные значения бэкенд отдаёт строками (Decimal),
// поэтому они описаны как Money и форматируются через Number().

export type Money = string | number;

export type UserRole = "user" | "admin";

export interface AuthUser {
  id: string;
  email: string;
  first_name: string;
  last_name: string;
  telegram_username: string | null;
  telegram_chat_id: string | null;
  role: UserRole;
  is_active: boolean;
  created_at: string;
}

export interface TokenPair {
  access_token: string;
  refresh_token: string;
  token_type: string;
  expires_in: number;
  user: AuthUser;
}

export interface TelegramRegistrationStart {
  verification_token: string;
  telegram_url: string;
  expires_at: string;
}

export interface TelegramRegistrationStatus {
  status: "pending" | "confirmed" | "expired" | "invalid";
}

export interface AuthEvent {
  id: string;
  user_id: string | null;
  email_attempted: string | null;
  event_type: string;
  success: boolean;
  ip_address: string | null;
  user_agent: string | null;
  details: string | null;
  created_at: string;
}

export interface Court {
  id: string;
  name: string;
  description: string | null;
  is_active: boolean;
  sort_order: number;
  created_at?: string;
  updated_at?: string;
}

export type SlotStatus = "free" | "held" | "booked" | "blocked" | "past" | "closed";
export type DayStatus = "past" | "out_of_horizon" | "no_plan" | "open" | "closed" | "scheduled";

export interface Slot {
  slot_start: string;
  slot_end: string;
  status: SlotStatus;
  price: Money;
  currency: string;
  is_bookable: boolean;
  is_mine: boolean;
  booking_id: string | null;
  group_id: string | null;
}

export interface DayAvailability {
  court_id: string;
  court_name: string;
  business_date: string;
  day_status: DayStatus;
  is_open: boolean;
  opens_at: string | null;
  slots: Slot[];
}

export type BookingStatus =
  | "held"
  | "confirmed"
  | "cancelled"
  | "blocked"
  | "expired"
  | "completed"
  | "no_show"
  | "no_pay";
export type PaymentStatus = "unpaid" | "pending" | "paid" | "refunded" | "failed";
export type BookingSource = "user" | "admin" | "system";

export interface Booking {
  id: string;
  group_id: string;
  court_id: string;
  court_name: string | null;
  user_id: string | null;
  user_name: string | null;
  user_email: string | null;
  business_date: string;
  slot_start: string;
  slot_end: string;
  status: BookingStatus;
  base_price: Money;
  discount_amount: Money;
  final_price: Money;
  currency: string;
  is_confirmed: boolean;
  is_paid: boolean;
  payment_status: PaymentStatus;
  hold_expires_at: string | null;
  admin_note: string | null;
  source: BookingSource;
  created_by_role: string;
  created_at: string;
  updated_at: string;
  cancelled_at: string | null;
  cancel_reason: string | null;
  penalty_resolved?: boolean;
  // Поля ниже приходят только в админских ответах.
  penalty_points?: number;
  penalty_resolved_at?: string | null;
  penalty_resolved_by_id?: string | null;
}

export interface BulkBookingStatusResponse {
  updated: number;
  groups: number;
}

export interface HoldResponse {
  group_id: string;
  expires_at: string;
  total_price: Money;
  total_discount: Money;
  currency: string;
  bookings: Booking[];
}

export interface GroupResponse {
  group_id: string;
  status: string;
  total_price: Money;
  currency: string;
  expires_at: string | null;
  bookings: Booking[];
}

export interface CancelResponse {
  cancelled: Booking[];
}

export interface Page<T> {
  items: T[];
  total: number;
  limit: number;
  offset: number;
}

export type MyBookings = Page<Booking>;
export type AdminBookings = Page<Booking>;
export type UsersPage = Page<AuthUser>;

export interface PriceRule {
  id: string;
  court_id: string | null;
  weekday: number;
  start_time: string;
  end_time: string;
  price: Money;
  currency: string;
  is_active: boolean;
  valid_from: string | null;
  valid_to: string | null;
  created_at: string;
  updated_at: string;
}

export interface PromoCode {
  id: string;
  code: string;
  description: string | null;
  discount_type: "percent" | "fixed";
  discount_value: Money;
  valid_from: string | null;
  valid_to: string | null;
  max_uses: number | null;
  used_count: number;
  is_active: boolean;
  created_at: string;
  updated_at: string;
}

export interface DayOpening {
  id: string;
  business_date: string;
  opens_at: string;
  is_open: boolean;
  opened_at: string | null;
  closed_at: string | null;
  mode: string;
}

export interface AuditEntry {
  id: string;
  actor_id: string | null;
  actor_email: string | null;
  actor_role: string | null;
  action: string;
  entity_type: string;
  entity_id: string | null;
  payload: Record<string, unknown> | null;
  created_at: string;
}

export interface NotificationCopyRecipient {
  channel: string;
  recipient: string;
}

export interface NotificationCopy {
  id: string;
  event_id: string;
  event_type: string;
  kind: string;
  subject: string;
  text_body: string;
  html_body: string | null;
  payload: Record<string, unknown> | null;
  recipients: NotificationCopyRecipient[] | null;
  is_read: boolean;
  read_at: string | null;
  created_at: string;
}

export interface NotificationCopyList {
  items: NotificationCopy[];
  total: number;
  unread: number;
  limit: number;
  offset: number;
}

export interface ErrorBody {
  code?: string;
  message?: string;
  detail?: string;
  details?: unknown;
}
