import type { Card } from "./types";

/** ASK-105: the headline, or the title of the first visual when there is none. */
export function headlineOf(card: Card): string | null {
  const first = card.kpi_cards?.[0] ?? card.charts?.[0] ?? card.tables?.[0];
  return card.headline ?? (card.route === "data" || card.route === "why" ? (first?.title ?? null) : null);
}
