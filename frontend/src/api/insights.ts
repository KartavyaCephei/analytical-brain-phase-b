/** Data hooks for Screen 7 (You're ready): the day-1 insights and the model summary counts. */
import { useQuery } from "@tanstack/react-query";
import { api, unwrap, type Schemas } from "./client";

export const insightsKey = ["insights", "day1"] as const;
export const modelSummaryKey = ["model", "summary"] as const;

/** While the first insights are still being prepared, ask again this often. */
export const PREPARING_POLL_MS = 5000;

export function fetchDay1Insights(): Promise<Schemas["Day1Insights"]> {
  return unwrap(api.GET("/insights/day1"));
}

/** Insight cards and suggested questions; asks again while no card exists yet. */
export function useDay1Insights() {
  return useQuery({
    queryKey: insightsKey,
    queryFn: fetchDay1Insights,
    refetchInterval: (query) => (query.state.data?.cards.length === 0 ? PREPARING_POLL_MS : false),
  });
}

export type ModelSummary = { tables: number; metrics: number; rules: number };

/** "74 tables · 24 metrics · 9 business rules": counted from the published model's lists. */
export async function fetchModelSummary(): Promise<ModelSummary> {
  const [tables, metrics, rules] = await Promise.all([
    unwrap(api.GET("/catalog/tables", { params: { query: { view: "recommended", limit: 1 } } })),
    unwrap(api.GET("/model/metrics", { params: { query: { limit: 1 } } })),
    unwrap(api.GET("/model/rules", { params: { query: { limit: 1 } } })),
  ]);
  return { tables: tables.selected_count, metrics: metrics.total, rules: rules.total };
}

export function useModelSummary() {
  return useQuery({ queryKey: modelSummaryKey, queryFn: fetchModelSummary });
}
