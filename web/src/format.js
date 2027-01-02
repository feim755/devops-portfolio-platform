// Small pure helpers, kept apart from the screens so they are easy to test.

export const MIN_PASSWORD_LENGTH = 10;

// "12.50" or "12,50" -> 1250 cents; anything else -> null.
export function parsePriceToCents(text) {
  const value = String(text).trim().replace(",", ".");
  if (!/^\d{1,6}(\.\d{1,2})?$/.test(value)) return null;
  return Math.round(Number(value) * 100);
}

export function formatPrice(cents, lang) {
  const locale = lang === "bg" ? "bg-BG" : "en-GB";
  return new Intl.NumberFormat(locale, { style: "currency", currency: "EUR" }).format(cents / 100);
}

export function formatDateTime(iso, lang) {
  const locale = lang === "bg" ? "bg-BG" : "en-GB";
  return new Intl.DateTimeFormat(locale, { dateStyle: "medium", timeStyle: "short" }).format(new Date(iso));
}

// <input type="datetime-local"> gives "2026-12-10T10:00" (local time, no zone).
// The booking API wants a zone, e.g. "2026-12-10T10:00:00+02:00".
export function toIsoWithOffset(localValue) {
  if (!/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$/.test(localValue)) return null;
  const date = new Date(localValue);
  if (Number.isNaN(date.getTime())) return null;
  const offset = -date.getTimezoneOffset();
  const sign = offset >= 0 ? "+" : "-";
  const hours = String(Math.floor(Math.abs(offset) / 60)).padStart(2, "0");
  const minutes = String(Math.abs(offset) % 60).padStart(2, "0");
  return `${localValue}:00${sign}${hours}:${minutes}`;
}
