/**
 * Numbers and dates on Screen 3, formatted for the user's locale (spec section 3:
 * "41,230", "16 Dec 2026"). A dash stands for "not known".
 */

export const UNKNOWN = "—";

/** `locale` undefined = the browser's language (the company locale is not in the API yet). */
export function formatCount(value: number | null, locale?: string): string {
  return value === null ? UNKNOWN : new Intl.NumberFormat(locale).format(value);
}

const UNITS: readonly [Intl.RelativeTimeFormatUnit, number][] = [
  ["year", 365 * 86_400_000],
  ["month", 30 * 86_400_000],
  ["day", 86_400_000],
  ["hour", 3_600_000],
  ["minute", 60_000],
];

/** "2 days ago", "3 months ago"; "Just now" under a minute. */
export function formatRelative(iso: string | null, now: number, locale?: string): string {
  if (iso === null) return UNKNOWN;
  const elapsed = now - Date.parse(iso);
  if (Number.isNaN(elapsed)) return UNKNOWN;
  const format = new Intl.RelativeTimeFormat(locale, { numeric: "always" });
  for (const [unit, size] of UNITS) {
    if (elapsed >= size) return format.format(-Math.floor(elapsed / size), unit);
  }
  return "Just now";
}

/** "16 Dec 2026" (in the locale's order), for the tooltip on "2 days ago". */
export function formatDay(iso: string | null, locale?: string): string {
  if (iso === null) return "Not known";
  return new Intl.DateTimeFormat(locale, { day: "numeric", month: "short", year: "numeric" }).format(
    new Date(iso),
  );
}
