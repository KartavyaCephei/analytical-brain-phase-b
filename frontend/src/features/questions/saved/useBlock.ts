import { useQueries, useQuery, type UseQueryResult } from "@tanstack/react-query";
import { api, type Schemas } from "../../../api/client";
import type { Slot } from "../boards/BlockBody";

type Run = Schemas["ViewRun"];

const query = (viewId: string, run: Run) => ({
  queryKey: ["block", viewId, run],
  queryFn: () => api.runView(viewId, run),
  retry: false,
});

function slot({ data, error, isFetching, refetch }: UseQueryResult<Schemas["BlockResult"]>): Slot {
  // An error of the block itself: "Try again" shows that it loads.
  return { result: isFetching && data?.status === "error" ? undefined : data, failed: error !== null && !isFetching, retry: () => void refetch() };
}

/** One run of a view (SAV-8): each block loads, fails and is tried again alone. The server decides about its cache. */
export function useBlock(viewId: string, run: Run = {}, enabled = true): Slot {
  return slot(useQuery({ ...query(viewId, run), enabled }));
}

export function useBlocks(viewIds: string[], run: Run): Slot[] {
  return useQueries({ queries: viewIds.map((id) => query(id, run)) }).map(slot);
}
