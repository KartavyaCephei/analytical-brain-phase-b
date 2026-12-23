/** Data hooks for Screen 5 (Confirm your business logic): the model lists, all pages. */
import { useQuery } from "@tanstack/react-query";
import { api, unwrap, type Schemas } from "./client";

/** The largest page the API returns; longer lists are fetched page by page. */
const PAGE_SIZE = 500;

type Page<T> = { total: number; offset: number; limit: number; items: T[] };

/** Every item of a paged list: the first page, then the rest until `total` is reached. */
export async function fetchAllPages<T>(page: (offset: number, limit: number) => Promise<Page<T>>): Promise<T[]> {
  const first = await page(0, PAGE_SIZE);
  const items = [...first.items];
  while (items.length < first.total) {
    const next = await page(items.length, PAGE_SIZE);
    if (next.items.length === 0) break;
    items.push(...next.items);
  }
  return items;
}

export const modelKey = ["model"] as const;
export const modelMetricsKey = [...modelKey, "metrics"] as const;
export const modelRulesKey = [...modelKey, "rules"] as const;
export const modelJoinsKey = [...modelKey, "joins"] as const;
export const modelHierarchiesKey = [...modelKey, "hierarchies"] as const;
export const modelDriversKey = [...modelKey, "drivers"] as const;

export function fetchModelMetrics(): Promise<Schemas["ModelMetric"][]> {
  return fetchAllPages((offset, limit) => unwrap(api.GET("/model/metrics", { params: { query: { offset, limit } } })));
}

export function fetchModelRules(): Promise<Schemas["ModelRule"][]> {
  return fetchAllPages((offset, limit) => unwrap(api.GET("/model/rules", { params: { query: { offset, limit } } })));
}

export function fetchModelJoins(): Promise<Schemas["ModelJoin"][]> {
  return fetchAllPages((offset, limit) => unwrap(api.GET("/model/joins", { params: { query: { offset, limit } } })));
}

export function fetchModelHierarchies(): Promise<Schemas["ModelHierarchy"][]> {
  return fetchAllPages((offset, limit) =>
    unwrap(api.GET("/model/hierarchies", { params: { query: { offset, limit } } })),
  );
}

/** "What drives your numbers": one item per metric. */
export function fetchModelDrivers(): Promise<Schemas["ModelDriver"][]> {
  return fetchAllPages((offset, limit) => unwrap(api.GET("/model/drivers", { params: { query: { offset, limit } } })));
}

export function useModelMetrics() {
  return useQuery({ queryKey: modelMetricsKey, queryFn: fetchModelMetrics });
}

export function useModelRules() {
  return useQuery({ queryKey: modelRulesKey, queryFn: fetchModelRules });
}

export function useModelJoins() {
  return useQuery({ queryKey: modelJoinsKey, queryFn: fetchModelJoins });
}

export function useModelHierarchies() {
  return useQuery({ queryKey: modelHierarchiesKey, queryFn: fetchModelHierarchies });
}

export function useModelDrivers() {
  return useQuery({ queryKey: modelDriversKey, queryFn: fetchModelDrivers });
}
