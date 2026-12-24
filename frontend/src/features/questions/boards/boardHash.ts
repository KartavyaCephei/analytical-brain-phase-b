/**
 * The state of one dashboard in the address: `#board/<id>/edit=1&period=30&f.<dimension>=<value>` (DSH-5). The route
 * reads only the first two parts, so the third one is free. It survives a reload, and Back goes through it.
 */
import { useSyncExternalStore } from "react";
import type { Schemas } from "../../../api/client";

export type PeriodDays = NonNullable<Schemas["ViewRun"]["period_days"]>;
export const PERIODS: PeriodDays[] = [7, 30, 90];
export type BoardState = { editing: boolean; days: PeriodDays | null; filters: Schemas["FilterChoice"][] };

export const emptyState: BoardState = { editing: false, days: null, filters: [] };

export function readBoardState(hash: string): BoardState {
  const query = new URLSearchParams(hash.split("/")[2] ?? "");
  return {
    editing: query.get("edit") === "1",
    days: PERIODS.find((d) => String(d) === query.get("period")) ?? null,
    filters: [...query].flatMap(([key, value]) => (key.startsWith("f.") && value ? [{ dimension: key.slice(2), value }] : [])),
  };
}

export function boardHash(id: string, { editing, days, filters }: BoardState): string {
  const query = new URLSearchParams();
  if (editing) query.set("edit", "1");
  if (days) query.set("period", String(days));
  for (const f of filters) query.set("f." + f.dimension, f.value);
  const text = query.toString();
  return "#board/" + id + (text ? "/" + text : "");
}

function subscribe(changed: () => void) {
  window.addEventListener("hashchange", changed);
  return () => {
    window.removeEventListener("hashchange", changed);
  };
}
export const useBoardState = () => readBoardState(useSyncExternalStore(subscribe, () => location.hash));
