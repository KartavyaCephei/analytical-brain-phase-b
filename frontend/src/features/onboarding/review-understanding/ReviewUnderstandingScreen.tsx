import { useQueryClient } from "@tanstack/react-query";
import { ArrowLeft, ArrowRight, CheckCheck, Play, RotateCw, X } from "lucide-react";
import { useCallback, useEffect, useId, useMemo, useRef, useState, type KeyboardEvent } from "react";
import { useNavigate } from "react-router";
import { useMe } from "../../../api/auth";
import { ApiError, type Schemas } from "../../../api/client";
import {
  bulkCards,
  requestChange as sendChangeRequest,
  retryRun,
  reviewCardsKey,
  statusKey,
  submitReview,
  useReviewCards,
  useStatus,
} from "../../../api/onboarding";
import { Alert } from "../../../components/Alert";
import { Button } from "../../../components/Button";
import { Observatory, type Reading } from "../../../components/DataMotion";
import { Drawer } from "../../../components/Drawer";
import { Modal } from "../../../components/Modal";
import { Skeleton } from "../../../components/Skeleton";
import { Toast } from "../../../components/Toast";
import { Tooltip } from "../../../components/Tooltip";
import { UndoToast, type UndoToastState } from "../../../components/UndoToast";
import { useToast } from "../../../components/useToast";
import { Page } from "../../../shell/Page";
import { routeForStage } from "../../../shell/steps";
import { FORBIDDEN_MESSAGE, can, isForbidden } from "../../auth/permissions";
import {
  SECTIONS,
  SECTION_PERMISSION,
  TAB_LABEL,
  columnsOf,
  guidedOrder,
  isReviewSection,
  isTable,
  pickableColumns,
  plural,
  summarise,
  type Card,
  type ReviewSection,
  type Tab,
} from "./cards";
import type { AddContext } from "./AddItems";
import { EvidencePanel } from "./EvidencePanel";
import { GuidedReview } from "./GuidedReview";
import { ReviewContext, type ReviewContextValue } from "./reviewContext";
import { AutoPanel, BusinessPanel, PrivacyPanel, ProblemsPanel, TablesPanel, TermsPanel } from "./SectionPanels";
import { SaveState } from "./SaveState";
import { useCardActions } from "./useCardActions";

const REVIEW = 2;
type ReviewTab = Tab | "guided";
const TABS: readonly Tab[] = [...SECTIONS, "auto"];
type Stage = Schemas["OnboardingStage"];
/** Before Review 2 is ready, and after it was submitted. */
const BEFORE_REVIEW_2 = new Set<Stage>(["company", "connection", "review_1", "understanding"]);
const AFTER_REVIEW_2 = new Set<Stage>(["modeling", "review_3", "validating", "published"]);
const SUBMIT_ROLE_TEXT = "Only a business reviewer or admin can submit this review.";

function LoadingReview() {
  return (
    <div className="flex flex-col gap-4">
      <span role="status" className="sr-only">
        Loading what we found…
      </span>
      <Skeleton className="h-16 w-full" />
      <div className="flex flex-col gap-4 rounded-card border border-border bg-surface p-6">
        <Skeleton className="h-5 w-40" />
        <Skeleton className="h-7 w-72" />
        <Skeleton className="h-4 w-full" />
        <Skeleton className="h-4 w-2/3" />
        <Skeleton className="h-32 w-full" />
      </div>
    </div>
  );
}

function submitErrorText(error: unknown): string {
  if (isForbidden(error)) return FORBIDDEN_MESSAGE;
  if (error instanceof ApiError) {
    if (error.code === "needs_you" || error.code === "items_need_you")
      return "Some items still need you. We've reloaded the list so you can find them.";
    if (error.code === "review_closed" || error.code === "review_submitted") return "This review is already submitted.";
    if (error.code === "not_at_review")
      return "This review is not open right now. Reload the page to see where you are.";
    if (error.isNetwork) return "Check your connection and try again.";
  }
  return "Please try again in a minute.";
}

function bulkErrorText(error: unknown): string {
  if (isForbidden(error)) return FORBIDDEN_MESSAGE;
  if (error instanceof ApiError && error.isNetwork) return "Check your connection and try again.";
  return "Please try again in a minute.";
}

/** Who can answer what another role is waiting on: "3 items need a data owner." */
function othersWaitingText(open: readonly Card[], canActOn: (card: Card) => boolean): string | null {
  const waiting = open.filter((c) => !canActOn(c));
  if (waiting.length === 0) return null;
  const dataOwner = waiting.filter((c) => c.section === "privacy" || c.section === "issues").length;
  const business = waiting.length - dataOwner;
  const parts = [
    dataOwner > 0 ? `${plural(dataOwner, "item")} ${dataOwner === 1 ? "needs" : "need"} a data owner` : null,
    business > 0 ? `${plural(business, "item")} ${business === 1 ? "needs" : "need"} a business reviewer` : null,
  ].filter((p): p is string => p !== null);
  return `${parts.join(" and ")}.`;
}

export function ReviewUnderstandingScreen() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const status = useStatus();
  const me = useMe();
  const cardsQuery = useReviewCards(REVIEW);
  const actions = useCardActions(REVIEW);
  const toast = useToast();
  const tablistId = useId();
  const hintId = useId();

  const stage = status.data?.stage;
  const submitted = stage !== undefined && AFTER_REVIEW_2.has(stage);
  // At Review 2 a re-run of the missed checks is running: show its progress, not the cards.
  const toppingUp = stage === "review_2" && status.data?.working === true;
  const notReady = (stage !== undefined && BEFORE_REVIEW_2.has(stage)) || toppingUp;
  const [rerunning, setRerunning] = useState(false);
  const rerun = async () => {
    setRerunning(true);
    try {
      await retryRun();
      await queryClient.invalidateQueries({ queryKey: statusKey });
      void navigate("/onboarding/working");
    } catch (error) {
      toast.show(
        error instanceof ApiError && error.status === 409
          ? "Nothing needs running again: every check finished."
          : "We couldn't start the checks again. Please try once more.",
      );
    } finally {
      setRerunning(false);
    }
  };
  const role = me.data?.role;
  const viewer = role === "viewer";
  const readOnly = submitted || viewer;

  const [mode, setMode] = useState<"guided" | "browse" | null>(null);
  const [tab, setTab] = useState<Tab>("business");
  const [queue, setQueue] = useState<string[] | null>(null);
  const [index, setIndex] = useState(0);
  const [selected, setSelected] = useState<string[]>([]);
  const [evidenceId, setEvidenceId] = useState<string | null>(null);
  const [undoToast, setUndoToast] = useState<UndoToastState>(null);
  const [bulkError, setBulkError] = useState<string | null>(null);
  const [summaryOpen, setSummaryOpen] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [submitError, setSubmitError] = useState<string | null>(null);
  const toastSeq = useRef(0);

  const items = useMemo(() => cardsQuery.data?.items ?? [], [cardsQuery.data]);
  const byId = useMemo(() => new Map(items.map((c) => [c.id, c])), [items]);
  const summary = useMemo(() => summarise(items), [items]);
  const shownMode = mode ?? (submitted || viewer ? "browse" : "guided");

  const canActOn = useCallback(
    (card: Card) => role !== undefined && isReviewSection(card.section) && can(role, SECTION_PERMISSION[card.section]),
    [role],
  );
  const canSubmit = role !== undefined && can(role, "review_meanings");
  const canShowPersonal = role !== undefined && can(role, "show_personal_data");

  /** The guided queue: frozen at the first step, so answered items keep their place. */
  const buildQueue = useCallback(() => guidedOrder(items.filter(canActOn)).map((c) => c.id), [items, canActOn]);
  const liveQueue = useMemo(() => queue ?? buildQueue(), [queue, buildQueue]);
  /** Items answered inside guided review keep their place (Previous / Undo); items answered elsewhere drop out. */
  const [guidedTouched, setGuidedTouched] = useState<ReadonlySet<string>>(new Set());
  const guidedReturnTo = useRef<string | undefined>(undefined);
  const guidedQueue = useMemo(
    () =>
      liveQueue.filter((id) => {
        const status = byId.get(id)?.status;
        return guidedTouched.has(id) || status === "needs_you" || status === "skipped";
      }),
    [liveQueue, byId, guidedTouched],
  );

  const showToast = toast.show;
  const requestChange = useCallback(
    async (card: Card, reason: string) => {
      try {
        await sendChangeRequest(REVIEW, { card_id: card.id, reason });
        showToast("Change requested. We'll re-run the steps after it.");
        await queryClient.invalidateQueries({
          queryKey: reviewCardsKey(REVIEW),
        });
        await queryClient.invalidateQueries({ queryKey: statusKey });
        return true;
      } catch (error) {
        setBulkError(
          isForbidden(error)
            ? FORBIDDEN_MESSAGE
            : error instanceof ApiError && error.status === 501
              ? "Requesting a change is not available yet. Ask your admin for help."
              : "We couldn't send your request. Please try again.",
        );
        return false;
      }
    },
    [queryClient, showToast],
  );

  const { act } = actions;
  // Confirming a table confirms its open columns with it (one batch, one Undo). A ref keeps
  // the latest bulk runner without rebuilding the context on every render.
  const confirmColumnsRef = useRef<(table: Card) => void>(() => undefined);
  const context: ReviewContextValue = useMemo(
    () => ({
      showTechnical: role === "admin" || role === "data_owner",
      readOnly,
      submitted,
      canAct: canActOn,
      canShowPersonal,
      act: (id, body) => {
        setQueue((old) => old ?? liveQueue);
        if (shownMode === "guided") setGuidedTouched((old) => new Set(old).add(id));
        act(id, body);
        if (body.action === "undo") showToast("Undone");
        const card = byId.get(id);
        if ((body.action === "confirm" || body.action === "edit") && card !== undefined && isTable(card)) {
          confirmColumnsRef.current(card);
        }
      },
      confirmColumns: (table) => {
        confirmColumnsRef.current(table);
      },
      openEvidence: (card) => {
        setEvidenceId(card.id);
      },
      requestChange,
      isSelected: (id) => selected.includes(id),
      toggleSelected: (id) => {
        setSelected((old) => (old.includes(id) ? old.filter((x) => x !== id) : [...old, id]));
      },
    }),
    [
      role,
      readOnly,
      submitted,
      canActOn,
      canShowPersonal,
      act,
      liveQueue,
      shownMode,
      showToast,
      requestChange,
      selected,
      byId,
    ],
  );

  const startGuided = (targetId?: string) => {
    setSelected([]);
    const fresh = buildQueue();
    setQueue(fresh);
    setGuidedTouched(new Set());
    const at = targetId === undefined ? 0 : fresh.indexOf(targetId);
    setIndex(Math.max(at, 0));
    setMode("guided");
  };

  const browse = () => {
    setMode("browse");
    const firstOpen = SECTIONS.find((s) => items.some((c) => c.section === s && c.status === "needs_you"));
    setTab(firstOpen ?? "business");
  };

  const skip = (id: string) => {
    const frozen = queue ?? liveQueue;
    act(id, { action: "skip" });
    setQueue([...frozen.filter((x) => x !== id), id]);
    // Nothing else left to answer after this one: the review is finished for now.
    const rest = guidedQueue.filter((x) => x !== id);
    const othersOpen = rest.slice(index).some((x) => byId.get(x)?.status === "needs_you");
    setIndex(othersOpen ? index : guidedQueue.length);
  };

  const showUndo = (message: string, onUndo: () => void) => {
    toastSeq.current += 1;
    setUndoToast({ id: toastSeq.current, message, onUndo });
  };

  const runBulk = async (
    body: Schemas["ConfirmHighConfidence"] | Schemas["ConfirmSelected"],
    message: (n: number) => string,
  ) => {
    setBulkError(null);
    setQueue((old) => old ?? liveQueue);
    try {
      const result = await bulkCards(body);
      const ids = new Set(result.card_ids);
      actions.setCards(items.filter((c) => ids.has(c.id)).map((c) => ({ ...c, status: "confirmed" as const })));
      setSelected([]);
      void queryClient.invalidateQueries({ queryKey: reviewCardsKey(REVIEW) });
      showUndo(message(result.updated), () => {
        void (async () => {
          try {
            await bulkCards({ action: "undo", batch_id: result.batch_id });
            showToast("Undone");
          } catch (error) {
            setBulkError(`We couldn't undo that. ${bulkErrorText(error)}`);
          }
          await queryClient.invalidateQueries({
            queryKey: reviewCardsKey(REVIEW),
          });
        })();
      });
    } catch (error) {
      setBulkError(`We couldn't confirm these items. ${bulkErrorText(error)}`);
    }
  };

  const confirmHigh = (section: ReviewSection) => {
    if (readOnly || role === undefined || !can(role, SECTION_PERMISSION[section])) return undefined;
    const any = items.some((c) => c.section === section && c.status === "needs_you" && c.confidence === "high");
    if (!any) return undefined;
    return () => {
      void runBulk(
        { action: "confirm_high_confidence", review: REVIEW, section },
        (n) => `Confirmed ${plural(n, "high-confidence item")}`,
      );
    };
  };

  useEffect(() => {
    confirmColumnsRef.current = (table: Card) => {
      const open = columnsOf(table, items)
        .filter((c) => c.status === "needs_you" && canActOn(c))
        .map((c) => c.id);
      if (readOnly || open.length === 0) return;
      void (async () => {
        for (let i = 0; i < open.length; i += 500) {
          await runBulk(
            { action: "confirm_selected", card_ids: open.slice(i, i + 500) },
            (n) => `Confirmed ${table.title} and ${plural(n, "column")}`,
          );
        }
      })();
    };
  });

  // Data problems: save every open one (500 per request, the bulk limit).
  const saveAll = (() => {
    if (readOnly || role === undefined || !can(role, SECTION_PERMISSION.issues)) return undefined;
    const open = items.filter((c) => c.section === "issues" && c.status === "needs_you").map((c) => c.id);
    if (open.length === 0) return undefined;
    return () => {
      void (async () => {
        for (let i = 0; i < open.length; i += 500) {
          await runBulk(
            { action: "confirm_selected", card_ids: open.slice(i, i + 500) },
            (n) => `Saved ${plural(n, "data problem")}`,
          );
        }
      })();
    };
  })();

  const openSubmit = async () => {
    setSubmitError(null);
    const saved = await actions.saveAll();
    if (saved) setSummaryOpen(true);
  };

  const submit = async () => {
    setSubmitting(true);
    try {
      await submitReview(REVIEW);
      await queryClient.invalidateQueries({ queryKey: statusKey });
      void navigate("/onboarding/working");
    } catch (error) {
      setSummaryOpen(false);
      setSubmitting(false);
      setSubmitError(submitErrorText(error));
      void queryClient.invalidateQueries({ queryKey: reviewCardsKey(REVIEW) });
    }
  };

  const firstNeedsYou = guidedOrder(items).find((c) => c.status === "needs_you");
  const needs = summary.needs_you;
  const evidenceCard = evidenceId === null ? undefined : byId.get(evidenceId);
  const othersWaiting = othersWaitingText(
    items.filter((c) => c.status === "needs_you"),
    canActOn,
  );

  const guided = shownMode === "guided" && !readOnly;
  const currentTab: ReviewTab = guided ? "guided" : tab;
  const tabs: readonly ReviewTab[] = readOnly ? TABS : ["guided", ...TABS];
  const selectTab = (next: ReviewTab) => {
    if (next === currentTab) return;
    setSelected([]);
    if (next === "guided") {
      // Come back to the same item, or the next one that still needs the user
      // (items answered in the tabs meanwhile drop out of the guided list).
      const at = guidedReturnTo.current === undefined ? -1 : liveQueue.indexOf(guidedReturnTo.current);
      if (at >= 0) {
        const open = (id: string) => {
          const status = byId.get(id)?.status;
          return status === "needs_you" || status === "skipped";
        };
        setIndex(liveQueue.slice(0, at).filter(open).length);
      }
      setGuidedTouched(new Set());
      setMode("guided");
    } else {
      if (currentTab === "guided") guidedReturnTo.current = guidedQueue[index];
      setQueue((old) => old ?? liveQueue);
      setTab(next);
      setMode("browse");
    }
  };

  const onTabKey = (event: KeyboardEvent<HTMLDivElement>) => {
    if (event.key !== "ArrowRight" && event.key !== "ArrowLeft") return;
    event.preventDefault();
    const offset = event.key === "ArrowRight" ? 1 : -1;
    const next = tabs[(tabs.indexOf(currentTab) + offset + tabs.length) % tabs.length] ?? "business";
    selectTab(next);
    document.getElementById(`${tablistId}-${next}`)?.focus();
  };

  const counter = (t: ReviewTab) => {
    if (t === "guided")
      return {
        count: guidedQueue.filter((id) => byId.get(id)?.status === "needs_you").length,
        open: true,
      };
    if (t === "auto") return { count: summary.auto_approved, open: false };
    return {
      count: items.filter((c) => c.section === t && c.status === "needs_you").length,
      open: true,
    };
  };

  const addContext: AddContext = {
    columns: pickableColumns(items),
    canShowPersonal,
    onAdded: () => {
      showToast("Added");
      void queryClient.invalidateQueries({ queryKey: reviewCardsKey(REVIEW) });
    },
  };

  const panelFor = (t: Tab) => {
    if (t === "auto") return <AutoPanel cards={items.filter((c) => c.status === "auto_approved")} />;
    const cards = items.filter((c) => c.section === t);
    const allowedToAdd = !readOnly && role !== undefined && can(role, SECTION_PERMISSION[t]);
    const props = {
      cards,
      onConfirmHigh: confirmHigh(t),
      add: allowedToAdd ? addContext : undefined,
    };
    switch (t) {
      case "business":
        return <BusinessPanel {...props} />;
      case "tables":
        return <TablesPanel {...props} />;
      case "privacy":
        return <PrivacyPanel {...props} />;
      case "issues":
        return <ProblemsPanel {...props} onSaveAll={saveAll} />;
      case "terms":
        return <TermsPanel {...props} />;
    }
  };

  const counts = `${needs === 0 ? "Nothing needs you" : `${String(needs)} need you`} · ${new Intl.NumberFormat().format(summary.auto_approved)} auto-approved${
    summary.rejected > 0 ? ` · ${String(summary.rejected)} marked not right` : ""
  }`;
  const started = summary.confirmed + summary.rejected + summary.skipped > 0;

  const reading: Reading =
    cardsQuery.data === undefined
      ? { value: "—", label: "Review" }
      : guided && index < guidedQueue.length
        ? {
            value: `${String(index + 1)} / ${String(guidedQueue.length)}`,
            label: "Review item",
            position: index / guidedQueue.length,
          }
        : {
            value: String(needs),
            label: "Need you",
            state: needs === 0 ? "aligned" : "idle",
          };
  const startAction = !readOnly && needs > 0 && (
    <Button
      variant="secondary"
      {...(shownMode === "guided" ? { icon: Play } : { iconAfter: ArrowRight })}
      onClick={() => {
        if (!guided) selectTab("guided");
        else document.getElementById(`${tablistId}-guided`)?.focus();
      }}
    >
      {started ? "Resume review" : "Start review"}
    </Button>
  );
  const activeId = guidedQueue[index];
  const active = activeId === undefined ? undefined : byId.get(activeId);
  const metrics = !guided || active?.section === "issues" ? [] : (active?.impact?.affects ?? []);

  let content;
  if (notReady) {
    content = (
      <Alert
        tone="info"
        title={toppingUp ? "We're running the missed checks again." : "We're still analysing your data."}
        actions={
          <Button
            variant="secondary"
            onClick={() => {
              void navigate("/onboarding/working");
            }}
          >
            See progress
          </Button>
        }
      >
        <p>
          {toppingUp
            ? "Your answers are kept. New findings are added to this review when the checks finish."
            : "This review opens when the analysis is finished. We'll email you."}
        </p>
      </Alert>
    );
  } else if (cardsQuery.isPending || me.isPending) {
    content = <LoadingReview />;
  } else if (cardsQuery.isError) {
    content = (
      <Alert
        tone="err"
        role="alert"
        title="We couldn't load what we found. Check your connection and try again."
        actions={
          <Button
            variant="secondary"
            icon={RotateCw}
            onClick={() => {
              void cardsQuery.refetch();
            }}
          >
            Retry
          </Button>
        }
      />
    );
  } else {
    content = (
      <div
        className={`grid flex-1 grid-cols-1 lg:grid-cols-[max(371px,35%)_minmax(0,1fr)] ${
          guided
            ? "grid-rows-[auto_auto_auto_1fr_auto] lg:grid-rows-[auto_auto_1fr_auto]"
            : "grid-rows-[auto_auto_1fr] lg:grid-rows-[auto_1fr]"
        }`}
      >
        <aside
          aria-label="Review overview"
          className={`border-border bg-page max-lg:border-b lg:border-r ${guided ? "lg:row-span-3" : "lg:row-span-2"}`}
        >
          <div className="grid grid-cols-[40%_1fr] content-center items-center gap-y-3 py-3 lg:sticky lg:top-14 lg:flex lg:flex-col lg:items-stretch lg:gap-4 lg:py-5">
            <div className="px-5 lg:px-7">
              <h2 className="eyebrow">Review progress</h2>
              <p className="mt-1 text-sm font-medium text-pretty text-text tabular-nums">{counts}</p>
            </div>
            <div className="mx-auto w-full max-w-[370px] max-lg:col-start-1 max-lg:row-span-2 max-lg:row-start-1 max-lg:max-w-56 max-sm:max-w-40">
              <Observatory scene="check-understanding" {...reading} />
            </div>
            {metrics.length > 0 && (
              <div key={activeId} className="mx-5 min-w-0 border-t border-border pt-3 motion-safe:animate-rise lg:mx-7">
                <h3 className="eyebrow">Affected metrics</h3>
                <ul className="mt-2 flex flex-col gap-1.5 text-sm text-text-2">
                  {metrics.map((metric) => (
                    <li key={metric} className="flex items-baseline gap-2 wrap-anywhere">
                      <span aria-hidden="true" className="size-1.5 shrink-0 rounded-full bg-brand" />
                      {metric}
                    </li>
                  ))}
                </ul>
              </div>
            )}
          </div>
        </aside>
        <div
          role="tablist"
          aria-label="Review sections"
          onKeyDown={onTabKey}
          className="flex min-w-0 flex-wrap items-center gap-x-3 border-b border-border px-4 pt-1 md:px-5 xl:px-8"
        >
          {tabs.map((t) => {
            const { count, open } = counter(t);
            const selectedTab = t === currentTab;
            return (
              <button
                key={t}
                id={`${tablistId}-${t}`}
                type="button"
                role="tab"
                aria-selected={selectedTab}
                aria-controls={`${tablistId}-panel`}
                tabIndex={selectedTab ? 0 : -1}
                className={`inline-flex min-h-10 items-center gap-1 border-b-2 text-[13px] font-medium whitespace-nowrap ${
                  selectedTab
                    ? "border-brand text-brand-text"
                    : "border-transparent text-muted hover:border-border-strong hover:text-text"
                }`}
                onClick={() => {
                  selectTab(t);
                }}
              >
                {t === "guided" ? "Guided review" : TAB_LABEL[t]}
                {count > 0 && (
                  <span
                    className={`rounded-full px-1.5 py-px text-xs tabular-nums ${selectedTab ? "bg-brand text-white" : "bg-hover text-text-2"}`}
                  >
                    {new Intl.NumberFormat().format(count)}
                    {open && <span className="sr-only"> to review</span>}
                  </span>
                )}
              </button>
            );
          })}
        </div>
        <div
          id={`${tablistId}-panel`}
          role="tabpanel"
          aria-labelledby={`${tablistId}-${currentTab}`}
          className={guided ? "contents" : "min-w-0 px-4 py-4 wrap-anywhere md:px-5 xl:px-8"}
        >
          {guided ? (
            <GuidedReview
              overview
              cards={byId}
              queue={guidedQueue}
              index={index}
              onIndex={(i) => {
                setQueue((old) => old ?? liveQueue);
                setIndex(i);
              }}
              onSkip={skip}
              onBrowse={browse}
              othersWaiting={othersWaiting}
            />
          ) : (
            panelFor(tab)
          )}
        </div>
      </div>
    );
  }

  const disabledReason = !canSubmit ? SUBMIT_ROLE_TEXT : null;
  const blocked = needs > 0;

  return (
    <ReviewContext.Provider value={context}>
      <Page
        scene="check-understanding"
        split={guided}
        headerAction={!notReady && cardsQuery.isSuccess && !me.isPending ? startAction : null}
        reading={reading}
        title="Check our understanding"
        subtitle="Make sure we understood your business and data correctly."
        width="wide"
        footer={
          <>
            <div className="flex items-center gap-2">
              <Button
                variant="secondary"
                icon={ArrowLeft}
                onClick={() => {
                  void navigate("/onboarding/choose-data");
                }}
              >
                Back
              </Button>
              {role === "admin" && !readOnly && !notReady && (
                <Button
                  variant="secondary"
                  icon={RotateCw}
                  onClick={() => {
                    void rerun();
                  }}
                  loading={rerunning}
                  loadingLabel="Starting…"
                >
                  Run missed checks again
                </Button>
              )}
            </div>
            <div className="flex min-w-0 flex-wrap items-center justify-end gap-2">
              {!readOnly && cardsQuery.data !== undefined && (
                <div className="flex flex-col items-end text-sm">
                  {blocked && canSubmit && (
                    <span id={hintId} className="font-medium text-warn tabular-nums">
                      {`${plural(needs, "item")} still need${needs === 1 ? "s" : ""} you`}
                    </span>
                  )}
                  <span className="flex flex-wrap justify-end gap-1 text-xs">
                    {blocked && canSubmit && firstNeedsYou !== undefined && canActOn(firstNeedsYou) && (
                      <button
                        type="button"
                        className="font-medium text-brand-text underline-offset-2 hover:underline"
                        onClick={() => {
                          startGuided(firstNeedsYou.id);
                        }}
                      >
                        Go to the first one
                      </button>
                    )}
                    <SaveState
                      status={actions.status}
                      onRetry={() => {
                        void actions.saveAll();
                      }}
                    />
                  </span>
                </div>
              )}
              {submitted ? (
                <Button
                  iconAfter={ArrowRight}
                  onClick={() => {
                    void navigate(routeForStage(stage));
                  }}
                >
                  Continue
                </Button>
              ) : disabledReason !== null ? (
                <Tooltip content={disabledReason}>
                  {(id) => (
                    <Button iconAfter={ArrowRight} disabled aria-describedby={id}>
                      Confirm and continue
                    </Button>
                  )}
                </Tooltip>
              ) : (
                <Button
                  iconAfter={ArrowRight}
                  disabled={cardsQuery.data === undefined || blocked || notReady}
                  aria-describedby={blocked ? hintId : undefined}
                  loading={submitting}
                  loadingLabel="Submitting…"
                  onClick={() => {
                    void openSubmit();
                  }}
                >
                  Confirm and continue
                </Button>
              )}
            </div>
          </>
        }
      >
        {viewer && !submitted && <Alert tone="info" title="Your role can view this review but not change it." />}
        {actions.status === "failed" && (
          <Alert
            tone="warn"
            role="alert"
            title="We couldn't save your last changes."
            actions={
              <Button
                variant="secondary"
                icon={RotateCw}
                onClick={() => {
                  void actions.saveAll();
                }}
              >
                Retry
              </Button>
            }
          >
            <p>Your answers are kept on this page but are not saved yet. We'll keep trying when you press Retry.</p>
          </Alert>
        )}
        {actions.problem !== null && (
          <Alert
            tone="err"
            role="alert"
            title={actions.problem}
            actions={
              <Button variant="ghost" icon={X} onClick={actions.clearProblem}>
                Dismiss
              </Button>
            }
          />
        )}
        {bulkError !== null && <Alert tone="err" role="alert" title={bulkError} />}
        {submitError !== null && (
          <Alert tone="err" role="alert" title="We couldn't submit your review.">
            <p>{submitError}</p>
          </Alert>
        )}

        {content}

        {shownMode === "browse" && selected.length > 0 && (
          <section
            aria-label="Bulk actions"
            className="sticky bottom-20 z-10 mx-auto flex items-center gap-4 rounded-card border border-border bg-surface px-4 py-2.5 shadow-lg"
          >
            <p className="text-sm font-medium text-text tabular-nums">{`${String(selected.length)} selected`}</p>
            <Button
              icon={CheckCheck}
              className="h-9"
              onClick={() => {
                void runBulk(
                  { action: "confirm_selected", card_ids: selected },
                  (n) => `Confirmed ${plural(n, "item")}`,
                );
              }}
            >
              Confirm all
            </Button>
            <Button
              variant="ghost"
              className="h-9"
              onClick={() => {
                setSelected([]);
              }}
            >
              Clear
            </Button>
          </section>
        )}

        {evidenceCard !== undefined && (
          <Drawer
            title="Why we think this"
            subtitle={evidenceCard.title}
            onClose={() => {
              setEvidenceId(null);
            }}
          >
            <EvidencePanel card={evidenceCard} heading={false} />
          </Drawer>
        )}

        {summaryOpen && (
          <Modal
            title="Submit your review?"
            onClose={() => {
              setSummaryOpen(false);
            }}
            actions={
              <>
                <Button
                  variant="secondary"
                  onClick={() => {
                    setSummaryOpen(false);
                  }}
                >
                  Go back
                </Button>
                <Button
                  iconAfter={ArrowRight}
                  loading={submitting}
                  loadingLabel="Submitting…"
                  onClick={() => {
                    void submit();
                  }}
                >
                  Submit
                </Button>
              </>
            }
          >
            <p>
              {`You confirmed ${String(summary.confirmed)}, changed ${String(summary.changed)}, marked ${String(summary.rejected)} not right. ${new Intl.NumberFormat().format(summary.auto_approved)} were auto-approved.`}
            </p>
            {summary.skipped > 0 && (
              <p className="text-muted">
                {`${plural(summary.skipped, "item")} left for later move${summary.skipped === 1 ? "s" : ""} to the next review.`}
              </p>
            )}
            <p className="text-muted">Next, we build your data model. You can leave while it runs.</p>
          </Modal>
        )}

        <Toast toast={toast.toast} onHide={toast.hide} />
        <UndoToast
          toast={undoToast}
          onHide={() => {
            setUndoToast(null);
          }}
        />
      </Page>
    </ReviewContext.Provider>
  );
}
