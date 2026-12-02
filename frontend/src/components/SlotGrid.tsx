// Сетка 30-минутных слотов. Используется на странице корта и в админке.

import type { DayAvailability, Slot } from "../api/types";
import { formatMoney, formatSlotRange, SLOT_STATUS_LABELS } from "../utils/format";

interface SlotGridProps {
  availability: DayAvailability;
  selected?: Set<string>;
  onToggle?: (slot: Slot) => void;
  compact?: boolean;
}

/** Интерактивная сетка слотов с подсветкой статусов. */
export function SlotGrid({ availability, selected, onToggle, compact = false }: SlotGridProps) {
  return (
    <div className={`slot-grid${compact ? " slot-grid-compact" : ""}`}>
      {availability.slots.map((slot) => {
        const isSelected = selected?.has(slot.slot_start) ?? false;
        const interactive = Boolean(onToggle) && slot.is_bookable;
        return (
          <button
            key={slot.slot_start}
            type="button"
            className={[
              "slot",
              `slot-${slot.status}`,
              isSelected ? "selected" : "",
              interactive ? "interactive" : "",
            ]
              .filter(Boolean)
              .join(" ")}
            disabled={!interactive}
            onClick={() => {
              if (interactive) onToggle?.(slot);
            }}
            title={`${formatSlotRange(slot.slot_start, slot.slot_end)} — ${
              SLOT_STATUS_LABELS[slot.status] ?? slot.status
            }`}
          >
            <span className="slot-time">
              {formatSlotRange(slot.slot_start, slot.slot_end)}
            </span>
            <span className="slot-price">
              {formatMoney(slot.price)} {slot.currency}
            </span>
            <span className="slot-status">
              {SLOT_STATUS_LABELS[slot.status] ?? slot.status}
            </span>
          </button>
        );
      })}
    </div>
  );
}

/** Легенда статусов слотов. */
export function SlotLegend() {
  const items: Array<[string, string]> = [
    ["free", "Свободно"],
    ["held", "Удерживается"],
    ["booked", "Занято"],
    ["blocked", "Закрыто"],
    ["past", "Прошло"],
  ];
  return (
    <div className="legend">
      {items.map(([status, label]) => (
        <span key={status} className="legend-item">
          <i className={`dot dot-${status}`} />
          {label}
        </span>
      ))}
    </div>
  );
}
