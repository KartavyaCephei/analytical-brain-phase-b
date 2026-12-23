import { useQueryClient } from "@tanstack/react-query";
import { useCallback, useMemo, useRef, useState } from "react";
import { ApiError, type Schemas } from "../../../api/client";
import { actOnCard, reviewCardsKey, type CardAction } from "../../../api/onboarding";
import { FORBIDDEN_MESSAGE, isForbidden } from "../../auth/permissions";
import { applyOptimistic, type Card } from "./cards";

/**
 * Spec 17 for card actions: every action shows at once (optimistic) and is saved
 * straight away, in order. A failed save is retried quietly; after 3 failed tries the
 * screen warns and offers Retry, and the answers stay on the page. A 403 or another
 * refusal is not retried: the cards are reloaded and `problem` says why. Undo uses the
 * card as it was before the last action, until the review is submitted.
 */

export type SaveStatus = "idle" | "saving" | "saved" | "failed";

export const MAX_TRIES = 3;
const RETRY_DELAYS_MS = [400, 800] as const;

type Pending = { id: string; body: CardAction };
type Page = Schemas["CardPage"];

function wait(ms: number): Promise<void> {
  return new Promise((resolve) => {
    window.setTimeout(resolve, ms);
  });
}

function refusalText(error: unknown): string {
  if (isForbidden(error)) return FORBIDDEN_MESSAGE;
  if (error instanceof ApiError && (error.code === "review_closed" || error.code === "review_submitted")) {
    return "This review is already submitted, so the item can't change here.";
  }
  if (error instanceof ApiError && error.code === "nothing_to_undo") return "There was nothing to undo on that item.";
  return "That change was not accepted. We've reloaded the items so you see what is saved.";
}

/** Network failures and server errors are worth retrying; refusals (4xx) are not. */
function retryable(error: unknown): boolean {
  return !(error instanceof ApiError) || error.isNetwork || error.status >= 500;
}

export function useCardActions(review: Schemas["ReviewNumber"]) {
  const queryClient = useQueryClient();
  const key = useMemo(() => reviewCardsKey(review), [review]);
  const [status, setStatus] = useState<SaveStatus>("idle");
  const [problem, setProblem] = useState<string | null>(null);
  const queue = useRef<Pending[]>([]);
  const running = useRef<Promise<boolean> | null>(null);
  const history = useRef(new Map<string, Card[]>());

  const getCard = useCallback(
    (id: string) => queryClient.getQueryData<Page>(key)?.items.find((c) => c.id === id),
    [queryClient, key],
  );

  const setCards = useCallback(
    (cards: readonly Card[]) => {
      const byId = new Map(cards.map((c) => [c.id, c]));
      queryClient.setQueryData<Page>(key, (old) =>
        old === undefined ? old : { ...old, items: old.items.map((c) => byId.get(c.id) ?? c) },
      );
    },
    [queryClient, key],
  );

  const send = useCallback(async (item: Pending): Promise<{ card: Card } | { error: unknown }> => {
    let last: unknown = null;
    for (let attempt = 0; attempt < MAX_TRIES; attempt += 1) {
      try {
        return { card: await actOnCard(item.id, item.body) };
      } catch (error) {
        last = error;
        if (!retryable(error)) break;
        const delay = RETRY_DELAYS_MS[attempt];
        if (delay !== undefined) await wait(delay);
      }
    }
    return { error: last };
  }, []);

  const flush = useCallback((): Promise<boolean> => {
    if (running.current !== null) return running.current;
    if (queue.current.length === 0) return Promise.resolve(true);
    setStatus("saving");
    const run = (async () => {
      while (queue.current.length > 0) {
        const item = queue.current[0];
        if (item === undefined) break;
        const result = await send(item);
        if ("card" in result) {
          queue.current.shift();
          // A later action on the same card is still waiting: keep showing its result.
          if (!queue.current.some((p) => p.id === item.id)) setCards([result.card]);
          continue;
        }
        if (retryable(result.error)) {
          running.current = null;
          setStatus("failed");
          return false;
        }
        queue.current.shift();
        history.current.delete(item.id);
        setProblem(refusalText(result.error));
        await queryClient.invalidateQueries({ queryKey: key });
      }
      running.current = null;
      setStatus("saved");
      return true;
    })();
    running.current = run;
    return run;
  }, [send, setCards, queryClient, key]);

  /** Do an action on a card: it shows straight away and is saved in the background. */
  const act = useCallback(
    (id: string, body: CardAction) => {
      const card = getCard(id);
      if (card === undefined) return;
      setProblem(null);
      if (body.action === "undo") {
        const earlier = history.current.get(id) ?? [];
        // Bulk confirms are not in the local history; the server still knows the way back.
        const previous = earlier.pop() ?? { ...card, status: "needs_you" as const, edited: false };
        setCards([previous]);
      } else {
        history.current.set(id, [...(history.current.get(id) ?? []), card]);
        setCards([applyOptimistic(card, body)]);
      }
      queue.current.push({ id, body });
      void flush();
    },
    [getCard, setCards, flush],
  );

  /** Save everything waiting, also after a failure (Retry, or before submitting). */
  const saveAll = useCallback(async (): Promise<boolean> => {
    if (running.current !== null) await running.current;
    return flush();
  }, [flush]);

  const clearProblem = useCallback(() => {
    setProblem(null);
  }, []);

  return { status, problem, act, saveAll, setCards, clearProblem };
}
