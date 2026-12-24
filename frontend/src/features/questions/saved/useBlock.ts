import { useQuery } from "@tanstack/react-query";
import { api, type Schemas } from "../../../api/client";
import type { Slot } from "../boards/BlockBody";

/** One run of a view (SAV-8): each block loads, fails and is tried again alone. The server decides about its cache. */
export function useBlock(viewId: string, run: Schemas["ViewRun"] = {}, enabled = true): Slot {
  const { data, error, isFetching, refetch } = useQuery({
    queryKey: ["block", viewId, run],
    queryFn: () => api.runView(viewId, run),
    retry: false,
    enabled,
  });
  // An error of the block itself: "Try again" shows that it loads.
  return { result: isFetching && data?.status === "error" ? undefined : data, failed: error !== null && !isFetching, retry: () => void refetch() };
}
