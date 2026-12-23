/** Mock content for Screen 7: three real-looking insight cards and three questions (spec section 21). */
import type { Schemas } from "../api/client";

export type InsightsVariant = "default" | "preparing" | "empty" | "error";

export function isInsightsVariant(value: string | null): value is InsightsVariant {
  return value === "default" || value === "preparing" || value === "empty" || value === "error";
}

const MONTHS = ["2026-06-01", "2026-07-01", "2026-08-01", "2026-09-01", "2026-10-01", "2026-11-01"];

function trend(values: readonly (number | null)[]): Schemas["PeriodValue"][] {
  return MONTHS.map((period, i) => ({ period, value: values[i] === null ? null : String(values[i]) }));
}

export const MOCK_INSIGHT_CARDS: Schemas["InsightCard"][] = [
  {
    metric_id: "a1111111-1111-4111-8111-111111111111",
    title: "Tertiary Volume",
    unit: "coils",
    latest: { period: "2026-11-01", value: "4080000" },
    change_pct: 6,
    change_basis: "month_on_month",
    trend: trend([3.6e6, 3.7e6, 3.65e6, 3.8e6, 3.85e6, 4.08e6]),
    observation: "Biggest rise: West zone",
  },
  {
    metric_id: "a2222222-2222-4222-8222-222222222222",
    title: "Primary Sales",
    unit: "₹",
    latest: { period: "2026-11-01", value: "4120000000" },
    change_pct: -2,
    change_basis: "vs_target",
    trend: trend([4.0e9, 4.1e9, 4.3e9, 4.2e9, 4.15e9, 4.12e9]),
    observation: "Biggest gap: 3 states",
  },
  {
    metric_id: "a3333333-3333-4333-8333-333333333333",
    title: "Active Retailers",
    unit: null,
    latest: { period: "2026-11-01", value: "41230" },
    change_pct: 3,
    change_basis: "month_on_month",
    trend: trend([39000, 39400, 39800, 40000, 40030, 41230]),
    observation: null,
  },
];

export const MOCK_INSIGHT_QUESTIONS: Schemas["SuggestedQuestion"][] = [
  { text: "Why did tertiary volume rise in November?" },
  { text: "Which zones are behind target this quarter?" },
  { text: "Top 10 distributors by sales" },
];

export function insightsContent(variant: InsightsVariant): Schemas["Day1Insights"] {
  if (variant === "preparing") return { version: "v1", cards: [], questions: [] };
  if (variant === "empty") {
    return {
      version: "v1",
      cards: MOCK_INSIGHT_CARDS.map((c) => ({
        ...c,
        latest: { ...c.latest, value: null },
        change_pct: null,
        change_basis: null,
        trend: trend([null, null, null, null, null, null]),
        observation: null,
      })),
      questions: MOCK_INSIGHT_QUESTIONS,
    };
  }
  return { version: "v1", cards: MOCK_INSIGHT_CARDS, questions: MOCK_INSIGHT_QUESTIONS };
}
