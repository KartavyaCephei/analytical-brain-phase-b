/** Data hooks for Review 3 "How to explain this metric" (the RCA rulebook sheet) and events (O4). */
import { useQuery } from "@tanstack/react-query";
import { api, unwrap, type Schemas } from "./client";
import { fetchAllPages, modelKey } from "./model";

export type RcaSheet = Schemas["RcaSheet"];
export type RcaEvent = Schemas["RcaEventItem"];
export type RcaEventDraft = Schemas["RcaEventDraft"];

export const rcaSheetKey = (metricId: string) => [...modelKey, "rca-sheet", metricId] as const;
export const rcaEventsKey = [...modelKey, "events"] as const;

export function fetchRcaSheet(metricId: string): Promise<RcaSheet> {
  return unwrap(api.GET("/model/metrics/{id}/rca-sheet", { params: { path: { id: metricId } } }));
}

export function useRcaSheet(metricId: string) {
  return useQuery({ queryKey: rcaSheetKey(metricId), queryFn: () => fetchRcaSheet(metricId) });
}

export function updateRcaSheet(metricId: string, body: Schemas["RcaSheetUpdate"]): Promise<RcaSheet> {
  return unwrap(api.PATCH("/model/metrics/{id}/rca-sheet", { params: { path: { id: metricId } }, body }));
}

export function approveRcaSheet(metricId: string): Promise<RcaSheet> {
  return unwrap(api.POST("/model/metrics/{id}/rca-sheet/approve", { params: { path: { id: metricId } } }));
}

export function fetchRcaEvents(): Promise<RcaEvent[]> {
  return fetchAllPages((offset, limit) => unwrap(api.GET("/model/events", { params: { query: { offset, limit } } })));
}

export function useRcaEvents() {
  return useQuery({ queryKey: rcaEventsKey, queryFn: fetchRcaEvents });
}

/** Add (no id) or edit an event; a person's event is saved as confirmed. */
export function saveRcaEvent(id: string | null, body: RcaEventDraft): Promise<RcaEvent> {
  return id === null
    ? unwrap(api.POST("/model/events", { body }))
    : unwrap(api.PUT("/model/events/{id}", { params: { path: { id } }, body }));
}

export function decideRcaEvent(id: string, decision: "approve" | "reject"): Promise<RcaEvent> {
  return decision === "approve"
    ? unwrap(api.POST("/model/events/{id}/approve", { params: { path: { id } } }))
    : unwrap(api.POST("/model/events/{id}/reject", { params: { path: { id } } }));
}
