import { useCallback, useEffect, useRef, useState } from "react";
import type { Schemas } from "../../../api/client";
import { saveSelection } from "../../../api/onboarding";
import { isForbidden } from "../../auth/permissions";

/**
 * Spec 17 auto-save: every tick is saved straight away. A failed save is retried
 * quietly; after 3 failed tries the screen warns and offers Retry. Ticks made while a
 * save is running are sent together in the next one, and the newest tick always wins.
 * A 403 (the user's role can't choose tables) is not retried: `forbidden` says why.
 */

export type SaveStatus = "idle" | "saving" | "saved" | "failed";
export type Tick = { kind: "table" | "column"; id: string; selected: boolean };

export const MAX_TRIES = 3;
/** Pause before the 2nd and 3rd try. */
const RETRY_DELAYS_MS = [400, 800] as const;

function wait(ms: number): Promise<void> {
  return new Promise((resolve) => {
    window.setTimeout(resolve, ms);
  });
}

function toBody(ticks: readonly Tick[]): Schemas["SelectionUpdate"] {
  return {
    tables: ticks.filter((t) => t.kind === "table").map((t) => ({ table_id: t.id, selected: t.selected })),
    columns: ticks.filter((t) => t.kind === "column").map((t) => ({ column_id: t.id, selected: t.selected })),
  };
}

const keyOf = (tick: Tick) => `${tick.kind}:${tick.id}`;

export function useAutoSave(onSaved: () => void) {
  const [status, setStatus] = useState<SaveStatus>("idle");
  const [forbidden, setForbidden] = useState(false);
  const pending = useRef(new Map<string, Tick>());
  const running = useRef<Promise<boolean> | null>(null);
  const onSavedRef = useRef(onSaved);
  useEffect(() => {
    onSavedRef.current = onSaved;
  }, [onSaved]);

  /** Send what is waiting, up to 3 tries. False if it could not be saved. */
  const sendOnce = useCallback(async (): Promise<boolean> => {
    const batch = [...pending.current.values()];
    pending.current.clear();
    for (let attempt = 0; attempt < MAX_TRIES; attempt += 1) {
      try {
        await saveSelection(toBody(batch));
        setForbidden(false);
        return true;
      } catch (error) {
        if (isForbidden(error)) {
          setForbidden(true);
          break;
        }
        const delay = RETRY_DELAYS_MS[attempt];
        if (delay !== undefined) await wait(delay);
      }
    }
    // Keep the failed ticks for the next try, unless the user has changed them since.
    for (const tick of batch) {
      if (!pending.current.has(keyOf(tick))) pending.current.set(keyOf(tick), tick);
    }
    return false;
  }, []);

  /** Save everything waiting; resolves true once all of it is saved. */
  const flush = useCallback((): Promise<boolean> => {
    if (running.current !== null) return running.current;
    if (pending.current.size === 0) return Promise.resolve(true);
    setStatus("saving");
    const run = (async () => {
      let ok = true;
      while (ok && pending.current.size > 0) {
        ok = await sendOnce();
        if (ok) onSavedRef.current();
      }
      running.current = null;
      setStatus(ok ? "saved" : "failed");
      return ok;
    })();
    running.current = run;
    return run;
  }, [sendOnce]);

  const queue = useCallback(
    (ticks: readonly Tick[]) => {
      if (ticks.length === 0) return;
      for (const tick of ticks) pending.current.set(keyOf(tick), tick);
      void flush();
    },
    [flush],
  );

  /** Save everything, including after an earlier failure (Retry, or before submitting). */
  const saveAll = useCallback(async (): Promise<boolean> => {
    if (running.current !== null) await running.current;
    return flush();
  }, [flush]);

  return { status, forbidden, queue, saveAll };
}
