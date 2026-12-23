import { ArrowLeft, ArrowRight, Check, CircleCheckBig, Keyboard, LayoutList, Wrench } from "lucide-react";
import { useEffect, useId, useState, type ReactNode } from "react";
import type { CardAction } from "../../../api/onboarding";
import { Button } from "../../../components/Button";
import { isAnswered, plural, type Card } from "./cards";
import { PiiChoice } from "./PiiChoice";
import { ReviewCard, type Panel } from "./ReviewCard";
import { useReview } from "./reviewContext";

const SHORTCUTS: readonly [string, string][] = [
  ["C", "Confirm and go to the next item"],
  ["E", "Edit"],
  ["N", "Not right"],
  ["↓ / ↑", "Next / previous item"],
  ["U", "Undo"],
];

/** How one item of the queue is shown when it is not a plain review card (Review 3). */
export type GuidedItem = {
  /** Replaces the review card (e.g. a question card); call onActed once it was answered. */
  render?: (onActed: () => void) => ReactNode;
  /** The guided bar's main button submits this form (and key C does too). */
  form?: string;
  primaryLabel?: string;
  /** Edit somewhere else (e.g. the metric builder) instead of the inline editor. */
  onEdit?: () => void;
};

type GuidedReviewProps = {
  overview?: boolean;
  /** The current version of every card in the queue. */
  cards: ReadonlyMap<string, Card>;
  queue: readonly string[];
  index: number;
  onIndex: (index: number) => void;
  /** "Skip for now": the item goes to the end of the queue. */
  onSkip: (id: string) => void;
  onBrowse: () => void;
  /** Items in the review only another role can answer ("2 items need a data owner"). */
  othersWaiting: string | null;
  /** Items shown differently from a plain review card (Review 3 questions and metrics). */
  itemFor?: (card: Card) => GuidedItem | undefined;
  /** The line under "That's everything that needed you." */
  doneHint?: string;
};

function isTyping(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false;
  return target.isContentEditable || ["INPUT", "TEXTAREA", "SELECT"].includes(target.tagName);
}

/** Spec 5.3: one item at a time, most important first, evidence inline. */
export function GuidedReview({
  overview = false,
  cards,
  queue,
  index,
  onIndex,
  onSkip,
  onBrowse,
  othersWaiting,
  itemFor,
  doneHint = "Look through the rest if you like, then choose Confirm and continue.",
}: GuidedReviewProps) {
  const { act } = useReview();
  const regionId = useId();
  const [panel, setPanel] = useState<{ id: string; panel: Panel }>({ id: "", panel: "none" });
  const [lastActed, setLastActed] = useState<string | null>(null);
  const [showKeys, setShowKeys] = useState(false);

  const total = queue.length;
  const finished = index >= total;
  const currentId = finished ? undefined : queue[index];
  const current = currentId === undefined ? undefined : cards.get(currentId);
  const answeredCount = queue.filter((id) => {
    const c = cards.get(id);
    return c !== undefined && isAnswered(c);
  }).length;
  const stillOpen = queue.filter((id) => cards.get(id)?.status === "needs_you").length;
  const currentPanel = current !== undefined && panel.id === current.id ? panel.panel : "none";
  const answered = current !== undefined && isAnswered(current);
  const custom = current === undefined ? undefined : itemFor?.(current);

  const go = (next: number) => {
    setPanel({ id: "", panel: "none" });
    onIndex(Math.max(0, Math.min(next, total)));
  };
  const actOn = (card: Card, body: CardAction) => {
    act(card.id, body);
    setLastActed(card.id);
  };
  // Review 2 has only confirm cards (questions come in Review 3).
  const primaryBody: CardAction | null = current === undefined || answered ? null : { action: "confirm" };
  const confirmNext = () => {
    if (custom?.form !== undefined) {
      const form = document.getElementById(custom.form);
      if (form instanceof HTMLFormElement) form.requestSubmit();
      return;
    }
    if (current === undefined || primaryBody === null) return;
    actOn(current, primaryBody);
    go(index + 1);
  };
  const undo = () => {
    if (current !== undefined && (answered || current.status === "skipped")) {
      actOn(current, { action: "undo" });
      return;
    }
    if (lastActed === null) return;
    const card = cards.get(lastActed);
    if (card === undefined) return;
    act(card.id, { action: "undo" });
    const at = queue.indexOf(card.id);
    if (at >= 0) go(at);
  };

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.altKey || event.ctrlKey || event.metaKey || isTyping(event.target)) return;
      if (document.querySelector("[aria-modal='true']") !== null) return;
      const key = event.key.toLowerCase();
      if (event.key === "ArrowDown") {
        event.preventDefault();
        go(index + 1);
      } else if (event.key === "ArrowUp") {
        event.preventDefault();
        go(index - 1);
      } else if (key === "u") {
        event.preventDefault();
        undo();
      } else if (current === undefined || answered) {
        return;
      } else if (key === "c") {
        event.preventDefault();
        confirmNext();
      } else if (custom?.render !== undefined) {
        return;
      } else if (key === "e" && current.section !== "issues") {
        // Without this the letter would be typed into the editor that opens.
        event.preventDefault();
        if (custom?.onEdit !== undefined) custom.onEdit();
        else setPanel({ id: current.id, panel: "edit" });
      } else if (key === "n" && current.section !== "issues") {
        event.preventDefault();
        setPanel({ id: current.id, panel: "reject" });
      }
    };
    window.addEventListener("keydown", onKey);
    return () => {
      window.removeEventListener("keydown", onKey);
    };
  });

  const primaryLabel = current?.section === "issues" ? "Save and next" : "Confirm and next";

  return (
    <section
      aria-labelledby={regionId}
      className={overview ? "contents" : "flex flex-col"}
    >
      <h2 id={regionId} className="sr-only">
        Guided review
      </h2>
      <div className={`flex flex-wrap items-center gap-x-6 gap-y-3 border-b border-border ${overview ? "px-5 py-1.5 max-sm:gap-x-3 max-sm:[&_progress]:min-w-10 max-sm:[&>div]:ml-auto xl:px-8" : "pb-4"}`}>
        <p className="text-sm font-medium text-text tabular-nums">
          {finished ? `${plural(total, "item")} reviewed` : `Item ${String(index + 1)} of ${String(total)}`}
        </p>
        <progress
          aria-label="Review progress"
          aria-valuemin={0}
          aria-valuemax={total}
          aria-valuenow={answeredCount}
          max={Math.max(total, 1)}
          value={total === 0 ? 1 : answeredCount}
          className="h-1.5 min-w-32 flex-1 appearance-none overflow-hidden rounded-full bg-hover [&::-moz-progress-bar]:bg-brand [&::-webkit-progress-bar]:bg-hover [&::-webkit-progress-value]:rounded-full [&::-webkit-progress-value]:bg-brand [&::-webkit-progress-value]:transition-all"
        />
        <div className="relative flex items-center gap-1">
          <Button
            variant="ghost"
            icon={Keyboard}
            aria-expanded={showKeys}
            aria-label="Keyboard shortcuts"
            className="h-8 px-2"
            onClick={() => { setShowKeys(!showKeys); }}
          />
          {!overview && (
            <Button variant="ghost" icon={LayoutList} className="h-8 px-2.5" onClick={onBrowse}>
              Browse all
            </Button>
          )}
          {showKeys && (
            <div className="absolute top-full right-0 z-20 mt-2 w-72 max-w-[calc(100vw-2.5rem)] rounded-card border border-border bg-surface p-4 shadow-lg">
              <p className="mb-2 text-sm font-semibold text-text">Keyboard shortcuts</p>
              <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1.5 text-sm">
                {SHORTCUTS.map(([keys, what]) => (
                  <div key={keys} className="contents">
                    <dt>
                      <kbd className="rounded border border-border-strong bg-subtle px-1.5 py-0.5 font-mono text-xs text-text-2">{keys}</kbd>
                    </dt>
                    <dd className="text-text-2">{what}</dd>
                  </div>
                ))}
              </dl>
            </div>
          )}
        </div>
      </div>

      {finished || current === undefined ? (
        <div className="flex flex-col items-center gap-3 px-6 py-14 text-center">
          <span className="inline-flex size-12 items-center justify-center rounded-full bg-ok-bg text-ok">
            <CircleCheckBig aria-hidden="true" className="size-6" strokeWidth={1.75} />
          </span>
          {stillOpen > 0 ? (
            <>
              <p className="text-2xl font-bold tracking-tight text-text">{plural(stillOpen, "item")} still need you.</p>
              <Button
                variant="secondary"
                onClick={() => {
                  const first = queue.findIndex((id) => cards.get(id)?.status === "needs_you");
                  go(first);
                }}
              >
                Go back to them
              </Button>
            </>
          ) : (
            <>
              <p className="text-2xl font-bold tracking-tight text-text">That&apos;s everything that needed you.</p>
              <p className="max-w-md text-sm text-muted">{othersWaiting ?? doneHint}</p>
              <Button variant="secondary" icon={LayoutList} onClick={onBrowse}>
                Review the rest
              </Button>
            </>
          )}
        </div>
      ) : (
        <>
          <div key={current.id} className={overview ? "min-w-0 px-5 py-4 motion-safe:animate-rise xl:px-8" : "motion-safe:animate-rise py-5"}>
            {custom?.render !== undefined ? (
              <div key={current.id}>
                {custom.render(() => {
                  setLastActed(current.id);
                  go(index + 1);
                })}
              </div>
            ) : (
            <ReviewCard
              key={current.id}
              card={current}
              mode="guided"
              overview={overview}
              level={2}
              panel={currentPanel}
              onPanel={(next) => { setPanel({ id: current.id, panel: next }); }}
              onActed={() => {
                setLastActed(current.id);
                go(index + 1);
              }}
              {...(custom?.onEdit === undefined ? {} : { onEdit: custom.onEdit })}
            >
              {current.section === "privacy" && !answered && (
                <PiiChoice
                  card={current}
                  onChosen={() => {
                    setLastActed(current.id);
                    go(index + 1);
                  }}
                />
              )}
            </ReviewCard>
            )}
          </div>
          <div className={`sticky bottom-0 z-10 flex flex-wrap items-center justify-between gap-2 border-t border-border bg-paper py-3 [&_button]:px-3 ${overview ? "col-span-full px-4 max-sm:[&>div]:ml-auto md:px-8" : ""}`}>
            <Button variant="secondary" icon={ArrowLeft} disabled={index === 0} onClick={() => { go(index - 1); }}>
              Previous
            </Button>
            <div className="flex flex-wrap items-center gap-2">
              {answered ? (
                <Button variant="secondary" iconAfter={ArrowRight} onClick={() => { go(index + 1); }}>
                  Next
                </Button>
              ) : (
                <>
                  <Button
                    variant="ghost"
                    onClick={() => {
                      setLastActed(current.id);
                      onSkip(current.id);
                    }}
                  >
                    Skip for now
                  </Button>
                  {custom?.form !== undefined ? (
                    <Button type="submit" form={custom.form} icon={Check} iconAfter={ArrowRight}>
                      {custom.primaryLabel ?? "Save answer and next"}
                    </Button>
                  ) : (
                    <Button
                      icon={current.section === "issues" ? Wrench : Check}
                      iconAfter={ArrowRight}
                      disabled={primaryBody === null}
                      onClick={confirmNext}
                    >
                      {custom?.primaryLabel ?? primaryLabel}
                    </Button>
                  )}
                </>
              )}
            </div>
          </div>
        </>
      )}
    </section>
  );
}
