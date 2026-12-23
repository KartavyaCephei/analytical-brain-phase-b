/** Words and numbers for Screen 7 insight cards. */
import type { Schemas } from "../../../api/client";
import { formatPeriod, formatValue } from "../review-model/format";

type Card = Schemas["InsightCard"];

const BASIS_TEXT: Record<Schemas["ChangeBasis"], string> = {
  month_on_month: "vs last month",
  vs_target: "vs target",
  year_on_year: "vs last year",
};

function decimals(n: number): string {
  return new Intl.NumberFormat(undefined, { maximumFractionDigits: 2 }).format(n);
}

/** "4.08 M coils", "₹412 cr", "41,230": big numbers are shortened to read at a glance. */
export function headlineValue(value: string | null, unit: string | null): string {
  if (value === null) return "—";
  const n = Number(value);
  if (!Number.isFinite(n)) return value;
  if (unit === "₹" && Math.abs(n) >= 1e7) return `₹${decimals(n / 1e7)} cr`;
  if (Math.abs(n) >= 1e6) {
    const text = `${decimals(n / 1e6)} M`;
    return unit === null || unit === "" ? text : unit.length <= 2 ? `${unit}${text}` : `${text} ${unit}`;
  }
  return formatValue(value, unit);
}

/** "6% vs last month" (the arrow icon shows the direction; the words say it too). */
export function changeText(card: Card): string | null {
  if (card.change_pct === null || card.change_basis === null) return null;
  return `${decimals(Math.abs(card.change_pct))}% ${BASIS_TEXT[card.change_basis]}`;
}

export function changeDirection(card: Card): "up" | "down" | "flat" {
  if (card.change_pct === null || card.change_pct === 0) return "flat";
  return card.change_pct > 0 ? "up" : "down";
}

/** Text summary for the chart (spec section 19): "Tertiary Volume rose 6% vs last month." */
export function trendSummary(card: Card): string {
  const text = changeText(card);
  const dir = changeDirection(card);
  if (text === null || dir === "flat") return `${card.title}: ${headlineValue(card.latest.value, card.unit)} in ${formatPeriod(card.latest.period)}.`;
  if (card.change_basis === "vs_target") {
    return `${card.title} is ${decimals(Math.abs(card.change_pct ?? 0))}% ${dir === "up" ? "above" : "below"} target.`;
  }
  return `${card.title} ${dir === "up" ? "rose" : "fell"} ${text}.`;
}
