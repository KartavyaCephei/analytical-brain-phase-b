/** Data hooks and calls for the rule and metric builders (B3.5, B3.6). Never SQL in or out. */
import { useQuery } from "@tanstack/react-query";
import { api, unwrap, type Schemas } from "./client";
import { fetchAllPages, modelKey } from "./model";

/** How many real values the value pick list shows (the most common first). */
const VALUES_LIMIT = 50;

export const modelDatasetsKey = [...modelKey, "datasets"] as const;

export function fetchModelDatasets(): Promise<Schemas["ModelDataset"][]> {
  return fetchAllPages((offset, limit) => unwrap(api.GET("/model/datasets", { params: { query: { offset, limit } } })));
}

/** The tables and columns the builders pick from: every page. */
export function useModelDatasets() {
  return useQuery({ queryKey: modelDatasetsKey, queryFn: fetchModelDatasets, staleTime: 5 * 60_000 });
}

/** Top real values of a column (masked when it holds personal data); off when `columnId` is null. */
export function useColumnValues(columnId: string | null) {
  return useQuery({
    queryKey: ["catalog", "column-values", columnId] as const,
    queryFn: () =>
      unwrap(
        api.GET("/catalog/columns/{id}/values", {
          params: { path: { id: columnId ?? "" }, query: { limit: VALUES_LIMIT } },
        }),
      ),
    enabled: columnId !== null,
    staleTime: 5 * 60_000,
  });
}

export function previewRule(body: Schemas["RulePreviewRequest"]): Promise<Schemas["RulePreview"]> {
  return unwrap(api.POST("/rules/preview", { body }));
}

/** Create (no id) or edit a rule; saved as Confirmed because the user wrote it. */
export function saveRule(id: string | null, body: Schemas["RuleDraft"]): Promise<Schemas["ModelRule"]> {
  return id === null
    ? unwrap(api.POST("/rules", { body }))
    : unwrap(api.PUT("/rules/{id}", { params: { path: { id } }, body }));
}

export function previewMetric(body: Schemas["MetricPreviewRequest"]): Promise<Schemas["MetricPreview"]> {
  return unwrap(api.POST("/metrics/preview", { body }));
}

/** Create (no id) or edit a metric; saved as Confirmed because the user wrote it. */
export function saveMetric(id: string | null, body: Schemas["MetricDraft"]): Promise<Schemas["ModelMetric"]> {
  return id === null
    ? unwrap(api.POST("/metrics", { body }))
    : unwrap(api.PUT("/metrics/{id}", { params: { path: { id } }, body }));
}
