import { useQueryClient } from "@tanstack/react-query";
import { ArrowLeft, ArrowRight, CheckCheck, MessageCircleQuestionMark, Play, RotateCw, X } from "lucide-react";
import { useCallback, useId, useMemo, useRef, useState, type KeyboardEvent, type ReactNode } from "react";
import { useNavigate } from "react-router";
import { useMe } from "../../../api/auth";
import { ApiError, type Schemas } from "../../../api/client";
import {
  modelKey,
  useModelHierarchies,
  useModelJoins,
  useModelMetrics,
  useModelRules,
} from "../../../api/model";
import { bulkCards, reviewCardsKey, statusKey, submitReview, useReviewCards, useStatus } from "../../../api/onboarding";
import { Alert } from "../../../components/Alert";
import { Button } from "../../../components/Button";
import { Observatory, type Reading } from "../../../components/DataMotion";
import { EmptyState } from "../../../components/EmptyState";
import { Modal } from "../../../components/Modal";
import { Skeleton } from "../../../components/Skeleton";
import { Toast } from "../../../components/Toast";
import { Tooltip } from "../../../components/Tooltip";
import { UndoToast, type UndoToastState } from "../../../components/UndoToast";
import { useToast } from "../../../components/useToast";
import { Page } from "../../../shell/Page";
import { routeForStage } from "../../../shell/steps";
import { FORBIDDEN_MESSAGE, can, isForbidden } from "../../auth/permissions";
import { plural, summarise, type Card } from "../review-understanding/cards";
import { GuidedReview, type GuidedItem } from "../review-understanding/GuidedReview";
import { ReviewContext, type ReviewContextValue } from "../review-understanding/reviewContext";
import { SaveState } from "../review-understanding/SaveState";
import { useCardActions } from "../review-understanding/useCardActions";
import { DriversPanel } from "./DriversPanel";
import { EventsPanel } from "./EventsPanel";
import { JoinsPanel } from "./JoinsPanel";
import { LevelsPanel } from "./LevelsPanel";
import { MetricBuilder } from "./metric-builder/MetricBuilder";
import { MetricsPanel } from "./MetricsPanel";
import { ModelContext, type ModelContextValue, type ModelItem } from "./modelContext";
import { QuestionCard } from "./QuestionCard";
import {
  BULK_SECTIONS,
  SECTION_PERMISSION_3,
  blocking,
  guidedOrder3,
  isOpenQuestion,
  isQuestion,
  othersText,
  sortQuestions,
} from "./review3";
import { RuleBuilder } from "./rule-builder/RuleBuilder";
import { RulesPanel } from "./RulesPanel";
import { QueryState, TabError, TabSkeleton } from "./TabStates";
import { TabActions } from "./tabActions";

const REVIEW = 3;
/** Card ids per bulk request (the API takes at most this many). */
const BULK_LIMIT = 500;
type Stage = Schemas["OnboardingStage"];
type Tab = "questions" | "metrics" | "rules" | "joins" | "levels" | "drivers" | "events";

type ReviewTab = Tab | "guided";
const TABS: readonly Tab[] = ["questions", "metrics", "rules", "joins", "levels", "drivers", "events"];
const TAB_LABEL: Record<Tab, string> = {
  questions: "Questions",
  metrics: "Metrics",
  rules: "Business rules",
  joins: "How tables connect",
  levels: "Levels",
  drivers: "What drives your numbers",
  events: "Events",
};
/** Before Review 3 is ready, and after it was submitted. */
const BEFORE_REVIEW_3 = new Set<Stage>(["company", "connection", "review_1", "understanding", "review_2", "modeling"]);
const AFTER_REVIEW_3 = new Set<Stage>(["validating", "published"]);
const SUBMIT_ROLE_TEXT = "Only a business reviewer or admin can submit this review.";
const DONE_HINT = "Look through the rest if you like, then choose Confirm and check numbers.";

type Builder = { kind: "metric"; id: string | null } | { kind: "rule"; id: string | null } | null;

function LoadingReview() {
  return (
    <div className="flex flex-col gap-4">
      <span role="status" className="sr-only">
        Loading your questions…
      </span>
      <Skeleton className="h-16 w-full" />
      <div className="flex flex-col gap-4 rounded-card border border-border bg-surface p-6">
        <Skeleton className="h-5 w-40" />
        <Skeleton className="h-7 w-72" />
        <Skeleton className="h-4 w-full" />
        <Skeleton className="h-10 w-full" />
        <Skeleton className="h-10 w-full" />
        <Skeleton className="h-10 w-full" />
      </div>
    </div>
  );
}

function errorText(error: unknown): string {
  if (isForbidden(error)) return FORBIDDEN_MESSAGE;
  if (error instanceof ApiError) {
    if (error.code === "needs_you" || error.code === "items_need_you") {
      return "Some items still need you. We've reloaded the list so you can find them.";
    }
    if (error.code === "review_closed" || error.code === "review_submitted") return "This review is already submitted.";
    if (error.code === "not_at_review") return "This review is not open right now. Reload the page to see where you are.";
    if (error.isNetwork) return "Check your connection and try again.";
  }
  return "Please try again in a minute.";
}

/** The questions tab: question cards by impact, answered ones collapsed (spec 5.2). */
function QuestionsPanel({ cards }: { cards: readonly Card[] }) {
  const sorted = sortQuestions(cards);
  const open = cards.filter(isOpenQuestion).length;
  if (sorted.length === 0) {
    return (
      <div className="rounded-card border border-border bg-surface">
        <EmptyState icon={MessageCircleQuestionMark} message="We have no questions for you. Everything was clear from your data." />
      </div>
    );
  }
  return (
    <div className="flex flex-col gap-4">
      <p className="text-sm text-muted">
        {open === 0
          ? "You've answered every question. You can still change an answer."
          : "We couldn't decide these from your data. The most important come first."}
      </p>
      {sorted.map((card) => (
        <QuestionCard key={card.id} card={card} mode="browse" />
      ))}
    </div>
  );
}

export function ReviewModelScreen() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const status = useStatus();
  const me = useMe();
  const metrics = useModelMetrics();
  const rules = useModelRules();
  const joins = useModelJoins();
  const hierarchies = useModelHierarchies();
  const cardsQuery = useReviewCards(REVIEW);
  const actions = useCardActions(REVIEW);
  const toast = useToast();
  const tablistId = useId();
  const hintId = useId();

  const [mode, setMode] = useState<"guided" | "browse" | null>(null);
  const [tab, setTab] = useState<Tab>("questions");
  const [queue, setQueue] = useState<string[] | null>(null);
  const [index, setIndex] = useState(0);
  const [builder, setBuilder] = useState<Builder>(null);
  const [undoToast, setUndoToast] = useState<UndoToastState>(null);
  const [bulkError, setBulkError] = useState<string | null>(null);
  const [summaryOpen, setSummaryOpen] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [submitError, setSubmitError] = useState<string | null>(null);
  const toastSeq = useRef(0);

  const stage = status.data?.stage;
  const notReady = stage !== undefined && BEFORE_REVIEW_3.has(stage);
  const submitted = stage !== undefined && AFTER_REVIEW_3.has(stage);
  const role = me.data?.role;
  const allowed = (permission: "edit_metrics" | "edit_rules" | "review_model") =>
    role !== undefined && !submitted && can(role, permission);
  const viewOnly = role !== undefined && !can(role, "edit_metrics") && !can(role, "edit_rules") && !can(role, "review_model");
  const readOnly = submitted || viewOnly;
  const canSubmit = role !== undefined && can(role, "review_model");

  const items = useMemo(() => cardsQuery.data?.items ?? [], [cardsQuery.data]);
  const byId = useMemo(() => new Map(items.map((c) => [c.id, c])), [items]);
  const byObject = useMemo(
    () => new Map(items.filter((c) => c.object_id !== null).map((c) => [c.object_id ?? "", c])),
    [items],
  );
  const questions = useMemo(() => items.filter(isQuestion), [items]);
  const summary = useMemo(() => summarise(items), [items]);

  const canActOn = useCallback(
    (card: Card) => {
      const permission = SECTION_PERMISSION_3[card.section];
      return role !== undefined && !submitted && permission !== undefined && can(role, permission);
    },
    [role, submitted],
  );
  const cardFor = useCallback(
    (item: ModelItem) => (item.card_id === null ? undefined : byId.get(item.card_id)) ?? byObject.get(item.id),
    [byId, byObject],
  );
  const stateOf = useCallback((item: ModelItem) => cardFor(item)?.status ?? item.review_state, [cardFor]);

  /** The guided queue: frozen at the first action, so answered items keep their place. */
  const buildQueue = useCallback(() => guidedOrder3(items.filter(canActOn)).map((c) => c.id), [items, canActOn]);
  const liveQueue = useMemo(() => queue ?? buildQueue(), [queue, buildQueue]);
  const canGuide = !readOnly && !cardsQuery.isError && liveQueue.length > 0;
  const guided = canGuide && mode !== "browse";
  const currentTab: ReviewTab = guided ? "guided" : tab;
  const tabs: readonly ReviewTab[] = canGuide ? ["guided", ...TABS] : TABS;

  const showToast = toast.show;
  const { act: cardAct } = actions;
  const act = useCallback(
    (id: string, body: Parameters<typeof cardAct>[1]) => {
      setQueue((old) => old ?? liveQueue);
      cardAct(id, body);
      if (body.action === "undo") showToast("Undone");
    },
    [cardAct, liveQueue, showToast],
  );

  const canEditMetrics = allowed("edit_metrics");
  const canEditRules = allowed("edit_rules");
  const canReview = allowed("review_model");
  const showTechnical = role === "admin" || role === "data_owner";
  const modelContext: ModelContextValue = useMemo(
    () => ({
      showTechnical,
      canEditMetrics,
      canEditRules,
      canReview,
      notAvailable: showToast,
      cardFor,
      stateOf,
      canActOn,
      act,
    }),
    [showTechnical, canEditMetrics, canEditRules, canReview, showToast, cardFor, stateOf, canActOn, act],
  );
  // The shared review card, guided review and evidence (Screen 4) read this context.
  const reviewContext: ReviewContextValue = useMemo(
    () => ({
      showTechnical,
      readOnly,
      submitted,
      canAct: canActOn,
      canShowPersonal: false,
      act,
      openEvidence: () => undefined,
      requestChange: () => Promise.resolve(false),
      isSelected: () => false,
      toggleSelected: () => undefined,
    }),
    [showTechnical, readOnly, submitted, canActOn, act],
  );

  /** Business names of the tables, from the connections (rules name the table they filter). */
  const datasetNames = useMemo(() => {
    const names = new Map<string, string>();
    for (const j of joins.data ?? []) {
      names.set(j.from_dataset_id, j.from_name);
      names.set(j.to_dataset_id, j.to_name);
    }
    return names;
  }, [joins.data]);
  const datasetName = useCallback((id: string) => datasetNames.get(id) ?? null, [datasetNames]);

  const openQuestions = questions.filter(isOpenQuestion).length;
  const counts: Record<Tab, number> = {
    questions: openQuestions,
    metrics: 0,
    rules: 0,
    joins: 0,
    levels: 0,
    drivers: 0,
    events: 0,
  };
  for (const c of items) {
    if (!isQuestion(c) && c.status === "needs_you" && c.section in counts) counts[c.section as Tab] += 1;
  }
  const blockers = blocking(items);
  const otherOpen = items.filter((c) => !isQuestion(c) && c.status === "needs_you").length;
  // Rule effects and "rules it uses" name the tables and rules: wait for those lists too.
  const sideListsPending = rules.isPending || joins.isPending;

  const startGuided = (targetId?: string) => {
    const fresh = buildQueue();
    setQueue(fresh);
    const at = targetId === undefined ? 0 : fresh.indexOf(targetId);
    setIndex(Math.max(at, 0));
    setMode("guided");
  };

  const browse = () => {
    setMode("browse");
    const firstOpen = TABS.find((t) => counts[t] > 0);
    setTab(firstOpen ?? "questions");
  };

  /** "Go to the first one": guided review for a question or metric, else its tab. */
  const goToFirst = () => {
    const first = guidedOrder3(blockers)[0] ?? blockers[0];
    if (first === undefined) return;
    if (buildQueue().includes(first.id)) {
      startGuided(first.id);
      return;
    }
    setMode("browse");
    if ((TABS as readonly string[]).includes(first.section)) setTab(first.section as Tab);
  };

  const skip = (id: string) => {
    const frozen = queue ?? liveQueue;
    cardAct(id, { action: "skip" });
    const rest = frozen.filter((x) => x !== id);
    const next = [...rest, id];
    setQueue(next);
    const othersOpen = rest.slice(index).some((x) => byId.get(x)?.status === "needs_you");
    setIndex(othersOpen ? index : next.length);
  };

  const itemFor = (card: Card): GuidedItem | undefined => {
    if (isQuestion(card)) {
      const form = `question-${card.id}`;
      return {
        form,
        primaryLabel: "Save answer and next",
        render: (onActed) => <QuestionCard card={card} mode="guided" level={2} formId={form} onAnswered={onActed} />,
      };
    }
    const metricId = card.object_id;
    if (card.section === "metrics" && metricId !== null && canEditMetrics) {
      return {
        onEdit: () => {
          setBuilder({ kind: "metric", id: metricId });
        },
      };
    }
    return undefined;
  };

  const showUndo = (message: string, onUndo: () => void) => {
    toastSeq.current += 1;
    setUndoToast({ id: toastSeq.current, message, onUndo });
  };

  /** Every open item of the tab this person may answer, whatever its confidence. */
  const openInTab = (section: Tab): Schemas["ReviewCard"][] =>
    readOnly || section === "events" || !BULK_SECTIONS.includes(section)
      ? []
      : items.filter((c) => c.section === section && c.kind === "confirm" && c.status === "needs_you" && canActOn(c));

  const confirmAll = async (section: Tab) => {
    setBulkError(null);
    setQueue((old) => old ?? liveQueue);
    const ids = openInTab(section).map((c) => c.id);
    const batches: string[] = [];
    const done = new Set<string>();
    try {
      for (let i = 0; i < ids.length; i += BULK_LIMIT) {
        const result = await bulkCards({ action: "confirm_selected", card_ids: ids.slice(i, i + BULK_LIMIT) });
        batches.push(result.batch_id);
        for (const id of result.card_ids) done.add(id);
      }
    } catch (error) {
      setBulkError(`We couldn't confirm these items. ${errorText(error)}`);
    }
    if (done.size === 0) return;
    actions.setCards(items.filter((c) => done.has(c.id)).map((c) => ({ ...c, status: "confirmed" as const })));
    void queryClient.invalidateQueries({ queryKey: reviewCardsKey(REVIEW) });
    showUndo(`Confirmed ${plural(done.size, "item")}`, () => {
      void (async () => {
        try {
          for (const batch of batches) await bulkCards({ action: "undo", batch_id: batch });
          showToast("Undone");
        } catch (error) {
          setBulkError(`We couldn't undo that. ${errorText(error)}`);
        }
        await queryClient.invalidateQueries({ queryKey: reviewCardsKey(REVIEW) });
      })();
    });
  };

  /** "Confirm all N" for the open tab; panels with an Add button show it beside theirs. */
  const confirmAllButton = (t: Tab): ReactNode => {
    const count = openInTab(t).length;
    return count > 0 ? <ConfirmAllButton count={count} tab={t} onConfirm={confirmAll} /> : null;
  };
  const IN_TOOLBAR: readonly Tab[] = ["metrics", "rules", "joins", "levels"];

  const openSubmit = async () => {
    setSubmitError(null);
    const saved = await actions.saveAll();
    if (saved) setSummaryOpen(true);
  };

  const submit = async () => {
    setSubmitting(true);
    try {
      const result = await submitReview(REVIEW);
      await queryClient.invalidateQueries({ queryKey: statusKey });
      void navigate(routeForStage(result.stage));
    } catch (error) {
      setSummaryOpen(false);
      setSubmitting(false);
      setSubmitError(errorText(error));
      void queryClient.invalidateQueries({ queryKey: reviewCardsKey(REVIEW) });
    }
  };

  const closeBuilder = () => {
    setBuilder(null);
  };
  /** After a builder saves: close it and reload the lists (metrics use rules, rules count metrics). */
  const saved = (message: string) => {
    setBuilder(null);
    showToast(message);
    void queryClient.invalidateQueries({ queryKey: modelKey });
  };

  const selectTab = (next: ReviewTab) => {
    if (next === currentTab) return;
    if (next === "guided") {
      setMode("guided");
    } else {
      setMode("browse");
      setTab(next);
    }
  };

  const onTabKey = (event: KeyboardEvent<HTMLDivElement>) => {
    if (event.key !== "ArrowRight" && event.key !== "ArrowLeft") return;
    event.preventDefault();
    const offset = event.key === "ArrowRight" ? 1 : -1;
    const next = tabs[(tabs.indexOf(currentTab) + offset + tabs.length) % tabs.length] ?? "questions";
    selectTab(next);
    document.getElementById(`${tablistId}-${next}`)?.focus();
  };

  const panelFor = (t: Tab): ReactNode => {
    switch (t) {
      case "questions":
        if (cardsQuery.isError) {
          return (
            <TabError
              what="questions"
              onRetry={() => {
                void cardsQuery.refetch();
              }}
            />
          );
        }
        return <QuestionsPanel cards={questions} />;
      case "drivers":
        return <DriversPanel />;
      case "events":
        return <EventsPanel />;
      case "metrics":
        if (!metrics.isError && sideListsPending) return <TabSkeleton label="Loading metrics…" />;
        return (
          <QueryState query={metrics} what="metrics">
            {(list) => (
              <MetricsPanel
                metrics={list}
                rules={rules.data ?? []}
                datasetName={datasetName}
                onCreate={() => {
                  setBuilder({ kind: "metric", id: null });
                }}
                onEdit={(m) => {
                  setBuilder({ kind: "metric", id: m.id });
                }}
              />
            )}
          </QueryState>
        );
      case "rules":
        if (!rules.isError && joins.isPending) return <TabSkeleton label="Loading business rules…" />;
        return (
          <QueryState query={rules} what="business rules">
            {(list) => (
              <RulesPanel
                rules={list}
                datasetName={datasetName}
                onCreate={() => {
                  setBuilder({ kind: "rule", id: null });
                }}
                onEdit={(r) => {
                  setBuilder({ kind: "rule", id: r.id });
                }}
              />
            )}
          </QueryState>
        );
      case "joins":
        return (
          <QueryState query={joins} what="connections">
            {(list) => <JoinsPanel joins={list} />}
          </QueryState>
        );
      case "levels":
        return (
          <QueryState query={hierarchies} what="levels">
            {(list) => <LevelsPanel hierarchies={list} />}
          </QueryState>
        );
    }
  };

  // Started: the user (not the AI) has answered, confirmed or skipped something.
  const started = items.some((c) => c.answered_by !== null);
  const metricsText = metrics.data === undefined ? null : plural(metrics.data.length, "metric");
  const firstOpenInQueue = liveQueue.find((id) => byId.get(id)?.status === "needs_you");

  const guidedCount = liveQueue.filter((id) => byId.get(id)?.status === "needs_you").length;
  const activeId = guided ? liveQueue[index] : undefined;
  const affected = activeId === undefined ? [] : byId.get(activeId)?.impact?.affects ?? [];
  const reading: Reading = cardsQuery.data === undefined ? { value: "—", label: "Review" }
    : activeId !== undefined
      ? { value: `${String(index + 1)} / ${String(liveQueue.length)}`, label: "Review item", position: index / liveQueue.length }
      : { value: String(blockers.length), label: "Need you", state: blockers.length === 0 ? "aligned" : "idle" };

  const startAction = !notReady && !me.isPending && canGuide && firstOpenInQueue !== undefined && (
    <Button
      variant="secondary"
      {...(guided ? { icon: Play } : { iconAfter: ArrowRight })}
      onClick={() => {
        if (!guided) startGuided(firstOpenInQueue);
        else document.getElementById(`${tablistId}-guided`)?.focus();
      }}
    >
      {started ? "Resume review" : "Start review"}
    </Button>
  );

  let content: ReactNode;
  if (notReady) {
    content = (
      <Alert
        tone="info"
        title="We're still building your business logic."
        actions={
          <Button variant="secondary" onClick={() => { void navigate(routeForStage(stage)); }}>
            See progress
          </Button>
        }
      >
        <p>This review opens when the work is finished. We&apos;ll email you.</p>
      </Alert>
    );
  } else if (cardsQuery.isPending || me.isPending) {
    content = <LoadingReview />;
  } else {
    content = (
      <div className={`grid flex-1 grid-cols-1 lg:grid-cols-[max(371px,35%)_minmax(0,1fr)] ${guided
        ? "grid-rows-[auto_auto_auto_1fr_auto] lg:grid-rows-[auto_auto_1fr_auto]"
        : "grid-rows-[auto_auto_1fr] lg:grid-rows-[auto_1fr]"}`}>
        <aside aria-label="Review overview" className={`border-border bg-page max-lg:border-b lg:border-r ${guided ? "lg:row-span-3" : "lg:row-span-2"}`}>
          <div className="grid grid-cols-[40%_1fr] content-center items-center gap-y-3 py-3 lg:sticky lg:top-14 lg:flex lg:flex-col lg:items-stretch lg:gap-4 lg:py-5">
            <div className="px-5 lg:px-7">
              <h2 className="eyebrow">Review progress</h2>
              <div className="flex flex-col gap-0.5">
                <p className="mt-1 text-sm font-medium text-text tabular-nums">
                  {`${openQuestions === 0 ? "All questions answered" : plural(openQuestions, "question")}${
                    metricsText === null ? "" : ` · ${metricsText} ready to check`
                  }`}
                </p>
                {otherOpen > 0 && (
                  <p className="text-sm text-muted tabular-nums">{`${plural(otherOpen, "other item")} need${otherOpen === 1 ? "s" : ""} you`}</p>
                )}
              </div>
            </div>
            <div className="mx-auto w-full max-w-[370px] max-lg:col-start-1 max-lg:row-span-2 max-lg:row-start-1 max-lg:max-w-56 max-sm:max-w-40">
              <Observatory scene="confirm-logic" {...reading} />
            </div>
            {affected.length > 0 && (
              <div key={activeId} className="mx-5 min-w-0 border-t border-border pt-3 motion-safe:animate-rise lg:mx-7">
                <h3 className="eyebrow">Affected metrics</h3>
                <ul className="mt-2 flex flex-col gap-1.5 text-sm text-text-2">
                  {affected.map((metric) => (
                    <li key={metric} className="flex items-baseline gap-2 wrap-anywhere">
                      <span aria-hidden="true" className="size-1.5 shrink-0 rounded-full bg-brand" />{metric}
                    </li>
                  ))}
                </ul>
              </div>
            )}
          </div>
        </aside>
        <div
          role="tablist"
          aria-label="Business logic sections"
          onKeyDown={onTabKey}
          className="flex min-w-0 flex-wrap items-center gap-x-3 border-b border-border px-4 pt-1 md:px-5 xl:px-8"
        >
          {tabs.map((t) => {
            const count = t === "guided" ? guidedCount : counts[t];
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
                className={`inline-flex min-h-10 items-center gap-1 border-b-2 text-[13px] font-medium whitespace-nowrap ${selectedTab
                  ? "border-brand text-brand-text"
                  : "border-transparent text-muted hover:border-border-strong hover:text-text"}`}
                onClick={() => { selectTab(t); }}
              >
                {t === "guided" ? "Guided review" : TAB_LABEL[t]}
                {count > 0 && (
                  <span className={`rounded-full px-1.5 py-px text-xs tabular-nums ${selectedTab ? "bg-brand text-white" : "bg-hover text-text-2"}`}>
                    {new Intl.NumberFormat().format(count)}
                    <span className="sr-only"> to review</span>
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
          className={guided ? "contents" : "flex min-w-0 flex-col gap-4 px-4 py-4 wrap-anywhere md:px-5 xl:px-8"}
        >
          {guided ? (
            <GuidedReview
              overview
              cards={byId}
              queue={liveQueue}
              index={index}
              onIndex={(i) => {
                setQueue((old) => old ?? liveQueue);
                setIndex(i);
              }}
              onSkip={skip}
              onBrowse={browse}
              othersWaiting={othersText(items.filter((c) => c.status === "needs_you" && !liveQueue.includes(c.id)))}
              itemFor={itemFor}
              doneHint={DONE_HINT}
            />
          ) : (
            <>
              {cardsQuery.isError && (
                <Alert
                  tone="err"
                  role="alert"
                  title="We couldn't load your questions and review items."
                  actions={
                    <Button variant="secondary" icon={RotateCw} onClick={() => { void cardsQuery.refetch(); }}>
                      Retry
                    </Button>
                  }
                >
                  <p>You can look at your business logic, but confirming needs them. Check your connection and try again.</p>
                </Alert>
              )}
              {!IN_TOOLBAR.includes(tab) && confirmAllButton(tab) !== null && (
                <div className="flex justify-end">{confirmAllButton(tab)}</div>
              )}
              <TabActions.Provider value={IN_TOOLBAR.includes(tab) ? confirmAllButton(tab) : null}>{panelFor(tab)}</TabActions.Provider>
            </>
          )}
        </div>
      </div>
    );
  }

  const blocked = blockers.length > 0;
  const firstBlocker = blockers[0];

  return (
    <ReviewContext.Provider value={reviewContext}>
      <ModelContext.Provider value={modelContext}>
        <Page scene="confirm-logic"
          split={guided}
          headerAction={startAction}
          reading={reading}
          title="Confirm your business logic"
          subtitle="Confirm how your numbers are calculated."
          width="wide"
          footer={
            <>
              <Button variant="secondary" icon={ArrowLeft} onClick={() => { void navigate("/onboarding/check-understanding"); }}>
                Back
              </Button>
              <div className="flex min-w-0 flex-wrap items-center justify-end gap-2">
                {!readOnly && cardsQuery.data !== undefined && (
                  <div className="flex flex-col items-end text-sm">
                    {blocked && canSubmit && (
                      <span id={hintId} className="font-medium text-warn tabular-nums">
                        {`${plural(blockers.length, "item")} still need${blockers.length === 1 ? "s" : ""} you`}
                      </span>
                    )}
                    <span className="flex flex-wrap justify-end gap-1 text-xs">
                      {blocked && canSubmit && firstBlocker !== undefined && canActOn(firstBlocker) && (
                        <button
                          type="button"
                          className="font-medium text-brand-text underline-offset-2 hover:underline"
                          onClick={goToFirst}
                        >
                          Go to the first one
                        </button>
                      )}
                      <SaveState status={actions.status} onRetry={() => { void actions.saveAll(); }} />
                    </span>
                  </div>
                )}
                {submitted ? (
                  <Button iconAfter={ArrowRight} onClick={() => { void navigate(routeForStage(stage)); }}>
                    Continue
                  </Button>
                ) : !canSubmit && role !== undefined ? (
                  <Tooltip content={SUBMIT_ROLE_TEXT}>
                    {(id) => (
                      <Button iconAfter={ArrowRight} disabled aria-describedby={id}>
                        Confirm and check numbers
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
                    onClick={() => { void openSubmit(); }}
                  >
                    Confirm and check numbers
                  </Button>
                )}
              </div>
            </>
          }
        >
          {viewOnly && !submitted && !notReady && (
            <Alert tone="info" title="Your role can view the business logic but not change it." />
          )}
          {actions.status === "failed" && (
            <Alert
              tone="warn"
              role="alert"
              title="We couldn't save your last changes."
              actions={
                <Button variant="secondary" icon={RotateCw} onClick={() => { void actions.saveAll(); }}>
                  Retry
                </Button>
              }
            >
              <p>Your answers are kept on this page but are not saved yet. We&apos;ll keep trying when you press Retry.</p>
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
            <Alert
              tone="err"
              role="alert"
              title="We couldn't submit your review."
              actions={
                blocked && firstBlocker !== undefined && canActOn(firstBlocker) ? (
                  <Button variant="secondary" onClick={goToFirst}>
                    Go to the first one
                  </Button>
                ) : undefined
              }
            >
              <p>{submitError}</p>
            </Alert>
          )}

          {content}

          {builder?.kind === "metric" && (
            <MetricBuilder
              {...(builder.id === null ? {} : { metricId: builder.id })}
              onClose={closeBuilder}
              onSaved={() => {
                saved("Metric saved");
              }}
            />
          )}
          {builder?.kind === "rule" && (
            <RuleBuilder
              {...(builder.id === null ? {} : { ruleId: builder.id })}
              onClose={closeBuilder}
              onSaved={() => {
                saved("Rule saved");
              }}
            />
          )}

          {summaryOpen && (
            <Modal
              title="Submit your review?"
              onClose={() => { setSummaryOpen(false); }}
              actions={
                <>
                  <Button variant="secondary" onClick={() => { setSummaryOpen(false); }}>
                    Go back
                  </Button>
                  <Button iconAfter={ArrowRight} loading={submitting} loadingLabel="Submitting…" onClick={() => { void submit(); }}>
                    Submit
                  </Button>
                </>
              }
            >
              <p>
                {`You confirmed ${String(summary.confirmed)}, changed ${String(summary.changed)}, marked ${String(summary.rejected)} not right. ${new Intl.NumberFormat().format(summary.auto_approved)} were auto-approved.`}
              </p>
              <p className="text-muted">Next, we check your numbers against figures you trust. You can leave while it runs.</p>
            </Modal>
          )}

          <Toast toast={toast.toast} onHide={toast.hide} />
          <UndoToast toast={undoToast} onHide={() => { setUndoToast(null); }} />
        </Page>
      </ModelContext.Provider>
    </ReviewContext.Provider>
  );
}

function ConfirmAllButton({ count, tab, onConfirm }: { count: number; tab: Tab; onConfirm: (t: Tab) => Promise<void> }) {
  return (
    <Button
      variant="secondary"
      icon={CheckCheck}
      className="h-9"
      onClick={() => {
        void onConfirm(tab);
      }}
    >
      {`Confirm all ${String(count)}`}
    </Button>
  );
}
