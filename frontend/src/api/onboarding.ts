/** Data hooks and calls for the onboarding screens, all through the typed client. */
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { api, unwrap, type Schemas } from "./client";

export const statusKey = ["onboarding", "status"] as const;

export function useStatus(poll = false) {
  return useQuery({
    queryKey: statusKey,
    refetchInterval: poll ? 3000 : false,
    queryFn: () => unwrap(api.GET("/onboarding/status")),
  });
}

/** Read authenticated SSE and refresh the authoritative status when it changes. */
export async function watchOnboarding(signal: AbortSignal, refresh: () => void) {
  const { data, response } = await api.GET("/onboarding/events", { parseAs: "stream", signal });
  if (!response.ok || !data) return;
  refresh();
  const reader = data.pipeThrough(new TextDecoderStream()).getReader();
  try {
    let buffer = "";
    while (!signal.aborted) {
      const { done, value } = await reader.read();
      if (done) break;
      buffer += value;
      const frames = buffer.split(/\r?\n\r?\n/);
      buffer = frames.pop() ?? "";
      if (frames.some((frame) => /^event: (step_started|step_progress|step_done|step_failed|findings|review_ready)\r?$/m.test(frame))) {
        refresh();
      }
    }
  } finally {
    reader.releaseLock();
  }
}

export function useEgressIps() {
  return useQuery({
    queryKey: ["connections", "egress-ips"],
    queryFn: () => unwrap(api.GET("/connections/egress-ips")),
    staleTime: Infinity,
  });
}

export function saveCompany(body: Schemas["SaveCompanyRequest"]) {
  return unwrap(api.PUT("/onboarding/company", { body }));
}

export function createConnection(body: Schemas["NewConnection"]) {
  return unwrap(api.POST("/connections", { body }));
}

export function testConnection(id: string) {
  return unwrap(api.POST("/connections/{id}/test", { params: { path: { id } } }));
}

export function activateConnection(id: string) {
  return unwrap(api.POST("/connections/{id}/activate", { params: { path: { id } } }));
}

/* Screen 3 · Choose your data (Review 1). */

export type TableQuery = {
  view: Schemas["TableView"];
  groupBy: Schemas["TableGrouping"];
  /** Search text; "" for none. */
  q: string;
};

export const catalogTablesKey = ["catalog", "tables"] as const;
export const catalogColumnsKey = ["catalog", "columns"] as const;

/** The largest page the API returns; bigger lists are fetched page by page. */
const PAGE_SIZE = 500;

/** Every table matching the view and search (all pages), with group counts. */
export async function fetchAllTables({ view, groupBy, q }: TableQuery): Promise<Schemas["CatalogTablePage"]> {
  const page = (offset: number) =>
    unwrap(
      api.GET("/catalog/tables", {
        params: {
          query: { view, group_by: groupBy, offset, limit: PAGE_SIZE, ...(q === "" ? {} : { q }) },
        },
      }),
    );
  const first = await page(0);
  const items = [...first.items];
  while (items.length < first.total) {
    const next = await page(items.length);
    if (next.items.length === 0) break;
    items.push(...next.items);
  }
  return { ...first, offset: 0, limit: items.length, items };
}

export function useCatalogTables(query: TableQuery, live = false) {
  return useQuery({
    queryKey: [...catalogTablesKey, query],
    queryFn: () => fetchAllTables(query),
    refetchInterval: live ? 10000 : false,
    placeholderData: keepPreviousData,
  });
}

/** How many tables we recommend (the subtitle's "We've selected 74 that look useful"). */
export function useRecommendedCount() {
  return useQuery({
    queryKey: [...catalogTablesKey, "recommended-count"],
    queryFn: async () => {
      const page = await unwrap(
        api.GET("/catalog/tables", { params: { query: { view: "recommended", limit: 1 } } }),
      );
      return { recommended: page.total, found: page.tables_found };
    },
    staleTime: Infinity,
  });
}

/** Every column of a table (all pages). */
export async function fetchAllColumns(tableId: string): Promise<Schemas["CatalogColumn"][]> {
  const page = (offset: number) =>
    unwrap(
      api.GET("/catalog/tables/{id}/columns", {
        params: { path: { id: tableId }, query: { offset, limit: PAGE_SIZE } },
      }),
    );
  const first = await page(0);
  const items = [...first.items];
  while (items.length < first.total) {
    const next = await page(items.length);
    if (next.items.length === 0) break;
    items.push(...next.items);
  }
  return items;
}

export function useTableColumns(tableId: string, live = false) {
  return useQuery({
    queryKey: [...catalogColumnsKey, tableId],
    queryFn: () => fetchAllColumns(tableId),
    refetchInterval: live ? 10000 : false,
  });
}

export function saveSelection(body: Schemas["SelectionUpdate"]) {
  return unwrap(api.PATCH("/catalog/selection", { body }));
}

export function submitReview(n: Schemas["ReviewNumber"]) {
  return unwrap(api.POST("/onboarding/reviews/{n}/submit", { params: { path: { n } } }));
}

/* Screens 4 and 5 · Review cards (C6). */

export type CardAction =
  | Schemas["ConfirmAction"]
  | Schemas["EditAction"]
  | Schemas["RejectAction"]
  | Schemas["AnswerAction"]
  | Schemas["UndoAction"]
  | Schemas["SkipAction"];
export type BulkCardAction = Schemas["ConfirmHighConfidence"] | Schemas["ConfirmSelected"] | Schemas["UndoBatch"];

export const reviewCardsKey = (n: Schemas["ReviewNumber"]) => ["reviews", n, "cards"] as const;

/** Every card of a review (all pages, all tabs); the screen splits them into tabs. */
export async function fetchAllCards(n: Schemas["ReviewNumber"]): Promise<Schemas["CardPage"]> {
  const page = (offset: number) =>
    unwrap(api.GET("/reviews/{n}/cards", { params: { path: { n }, query: { offset, limit: PAGE_SIZE } } }));
  const first = await page(0);
  const items = [...first.items];
  while (items.length < first.total) {
    const next = await page(items.length);
    if (next.items.length === 0) break;
    items.push(...next.items);
  }
  return { ...first, offset: 0, limit: items.length, items };
}

export function useReviewCards(n: Schemas["ReviewNumber"]) {
  return useQuery({
    queryKey: reviewCardsKey(n),
    queryFn: () => fetchAllCards(n),
    staleTime: Infinity,
  });
}

export function actOnCard(id: string, body: CardAction) {
  return unwrap(api.PATCH("/cards/{id}", { params: { path: { id } }, body }));
}

export function bulkCards(body: BulkCardAction) {
  return unwrap(api.POST("/cards/bulk", { body }));
}

export function fetchOtherCount(id: string, value: string) {
  return unwrap(api.GET("/cards/{id}/other-count", { params: { path: { id }, query: { value } } }));
}

export function requestChange(n: Schemas["ReviewNumber"], body: Schemas["ChangeRequest"]) {
  return unwrap(api.POST("/reviews/{n}/change-requests", { params: { path: { n } }, body }));
}

/** The live count under a typed "Other" value (spec 5.2); `value` is already debounced. */
export function useOtherCount(id: string, value: string, enabled: boolean) {
  const trimmed = value.trim();
  return useQuery({
    queryKey: ["cards", id, "other-count", trimmed],
    queryFn: () => fetchOtherCount(id, trimmed),
    enabled: enabled && trimmed !== "",
    staleTime: 60_000,
    placeholderData: keepPreviousData,
  });
}

/** Try again for a stopped run (admin only): continues from the last saved step. */
export function retryRun() {
  return unwrap(api.POST("/onboarding/runs/retry"));
}
