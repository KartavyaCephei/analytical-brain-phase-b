import { BookOpen, ChartNoAxesColumn, Check, ChevronDown, ChevronUp, Pencil, RotateCw, Search, TriangleAlert, Undo2 } from "lucide-react";
import { useId, useMemo, useState, type ReactNode } from "react";
import type { Schemas } from "../../../api/client";
import { useModelDrivers, useModelMetrics } from "../../../api/model";
import { Alert } from "../../../components/Alert";
import { Button } from "../../../components/Button";
import { ConfidenceBadge } from "../../../components/ConfidenceBadge";
import { EmptyState } from "../../../components/EmptyState";
import { borderFor, inputClass } from "../../../components/inputStyles";
import { StatusPill } from "../../../components/StatusPill";
import { DriverBars } from "./charts/DriverBars";
import { shareWords } from "./charts/driverSummary";
import { DriverTree } from "./DriverTree";
import { metricName } from "./format";
import { useModel } from "./modelContext";
import { RcaSheetPanel } from "./RcaSheetPanel";
import { TabSkeleton } from "./TabStates";

type Driver = Schemas["ModelDriver"];
type Card = Schemas["ReviewCard"];
type Confidence = NonNullable<Driver["confidence"]>;

/** The search box appears once there are this many metrics. */
const SEARCH_FROM = 6;
const NOTE_MAX = 1000;

/** What a number is compared with, as the end of "We compare X with …" (spec Tab 6). */
const BENCHMARK_TEXT: Record<Schemas["BenchmarkType"], string> = {
  target: "the target",
  historical_baseline: "the same month last year",
  seasonal_baseline: "what is usual for this time of year",
  peer: "other regions",
  threshold: "a fixed level",
};

const CONFIDENCE_ORDER: Record<Confidence, number> = { low: 0, medium: 1, high: 2 };

/** One metric with all its drivers: the API may send a driver per column for the same metric. */
type DriverGroup = {
  key: string;
  metricId: string;
  name: string;
  drivers: Driver[];
  madeOf: string[];
  addsUp: boolean | null;
  explainedBy: Schemas["DriverDimension"][];
  comparedWith: Schemas["BenchmarkType"][];
  outside: string[];
  confidence: Confidence | null;
};

function unique<T>(items: readonly T[]): T[] {
  return [...new Set(items)];
}

/** Drivers of the same metric become one group, in the order they first appear. */
function groupDrivers(drivers: readonly Driver[]): DriverGroup[] {
  const groups = new Map<string, Driver[]>();
  for (const d of drivers) groups.set(d.metric_id, [...(groups.get(d.metric_id) ?? []), d]);
  return [...groups.values()].flatMap((list): DriverGroup[] => {
    const first = list[0];
    if (first === undefined) return [];
    const dims = new Map<string, Schemas["DriverDimension"]>();
    for (const dim of list.flatMap((d) => d.explained_by)) {
      const old = dims.get(dim.name);
      if (old === undefined || dim.share > old.share) dims.set(dim.name, dim);
    }
    const checks = list.map((d) => d.adds_up).filter((a): a is boolean => a !== null);
    const confidences = list.map((d) => d.confidence).filter((c): c is Confidence => c !== null);
    return [
      {
        key: first.id,
        metricId: first.metric_id,
        name: first.metric_name,
        drivers: list,
        madeOf: unique(list.flatMap((d) => d.made_of)),
        addsUp: checks.length === 0 ? null : checks.every(Boolean),
        explainedBy: [...dims.values()].sort((a, b) => b.share - a.share),
        comparedWith: unique(list.flatMap((d) => d.compared_with)),
        outside: unique(list.flatMap((d) => d.outside_factors)),
        confidence: confidences.sort((a, b) => CONFIDENCE_ORDER[a] - CONFIDENCE_ORDER[b])[0] ?? null,
      },
    ];
  });
}

/** One line of a driver card: "Made up of:  …". The label names the group for screen readers. */
function Line({ label, children }: { label: string; children: ReactNode }) {
  const id = useId();
  return (
    <div role="group" aria-labelledby={id} className="grid gap-1 sm:grid-cols-[12rem_minmax(0,1fr)] sm:gap-4">
      <span id={id} className="text-sm text-muted">
        {label}
      </span>
      <div className="text-sm text-text">{children}</div>
    </div>
  );
}

function AddsUp({ addsUp }: { addsUp: boolean | null }) {
  if (addsUp === null) return null;
  return addsUp ? (
    <span className="inline-flex items-center gap-1 text-xs font-medium text-ok">
      <Check aria-hidden="true" className="size-3.5" strokeWidth={2} />
      adds up
    </span>
  ) : (
    <span className="inline-flex items-center gap-1 text-xs font-medium text-warn">
      <TriangleAlert aria-hidden="true" className="size-3.5" strokeWidth={2} />
      Doesn&apos;t add up
    </span>
  );
}

type EditorProps = {
  onSave: (note: string) => void;
  onCancel: () => void;
};

function ChangeEditor({ onSave, onCancel }: EditorProps) {
  const boxId = useId();
  const errorId = useId();
  const [note, setNote] = useState("");
  const [tried, setTried] = useState(false);
  const missing = note.trim() === "";
  return (
    <div className="flex flex-col gap-2 border-t border-border pt-4">
      <label htmlFor={boxId} className="text-sm font-medium text-text">
        What should we change?
      </label>
      <textarea
        id={boxId}
        value={note}
        rows={3}
        maxLength={NOTE_MAX}
        placeholder="For example: price changes matter more than zones."
        aria-invalid={tried && missing}
        aria-describedby={tried && missing ? errorId : undefined}
        className={`${inputClass} ${borderFor(tried && missing)} h-auto max-w-2xl py-2`}
        onChange={(e) => {
          setNote(e.target.value);
        }}
      />
      {tried && missing && (
        <p id={errorId} role="alert" className="text-sm text-err">
          Tell us what to change, or cancel.
        </p>
      )}
      <div className="flex gap-2">
        <Button
          icon={Check}
          className="h-9"
          onClick={() => {
            if (missing) {
              setTried(true);
              return;
            }
            onSave(note.trim());
          }}
        >
          Save and confirm
        </Button>
        <Button variant="secondary" className="h-9" onClick={onCancel}>
          Cancel
        </Button>
      </div>
    </div>
  );
}

/** [✓] [✎] for all the metric's open cards at once (saved in the background by the screen); Undo once answered. */
function DriverActions({
  cards,
  name,
  editing,
  onEdit,
  onChangeSheet,
}: {
  cards: Card[];
  name: string;
  editing: boolean;
  onEdit: () => void;
  /** Already decided (confirmed or auto-approved): change it in "How to explain this metric". */
  onChangeSheet: () => void;
}) {
  const { act } = useModel();
  const open = cards.filter((c) => c.status === "needs_you" || c.status === "skipped");
  const answered = cards.filter((c) => c.status === "confirmed" || c.status === "rejected");
  const auto = cards.filter((c) => c.status === "auto_approved");
  if (open.length === 0) {
    return (
      <>
        {auto.length > 0 && (
          <Button
            variant="secondary"
            icon={Check}
            className="h-8 px-2.5"
            aria-label={`Confirm what drives ${name}`}
            onClick={() => {
              for (const c of auto) act(c.id, { action: "confirm" });
            }}
          >
            Confirm
          </Button>
        )}
        {answered.length > 0 && (
          <Button
            variant="ghost"
            icon={Undo2}
            className="h-8 px-2.5"
            aria-label={`Undo ${name}`}
            onClick={() => {
              for (const c of answered) act(c.id, { action: "undo" });
            }}
          >
            Undo
          </Button>
        )}
        <Button
          variant="secondary"
          icon={Pencil}
          className="h-8 px-2.5"
          aria-label={`Edit what drives ${name}`}
          onClick={onChangeSheet}
        >
          Edit
        </Button>
      </>
    );
  }
  if (editing) return null;
  return (
    <>
      <Button
        variant="secondary"
        icon={Check}
        className="h-8 px-2.5"
        aria-label={`Confirm what drives ${name}`}
        onClick={() => {
          for (const c of open) act(c.id, { action: "confirm" });
        }}
      >
        Confirm
      </Button>
      <Button
        variant="secondary"
        icon={Pencil}
        className="h-8 px-2.5"
        aria-label={`Edit what drives ${name}`}
        onClick={onEdit}
      >
        Change
      </Button>
    </>
  );
}

function listWords(items: readonly string[]): string {
  if (items.length <= 1) return items.join("");
  return `${items.slice(0, -1).join(", ")} and ${items.at(-1) ?? ""}`;
}

/** The group's review state: open while any of its drivers still needs the user. */
function groupState(states: Schemas["ReviewState"][]): Schemas["ReviewState"] {
  for (const s of ["needs_you", "skipped", "rejected", "confirmed", "auto_approved"] as const) {
    if (states.includes(s)) return s;
  }
  return states[0] ?? "needs_you";
}

function DriverCard({ group, partNames }: { group: DriverGroup; partNames: string[] }) {
  const { cardFor, stateOf, canActOn, act, canReview } = useModel();
  const [editing, setEditing] = useState(false);
  const [sheetOpen, setSheetOpen] = useState(false);
  const sheetId = useId();
  const name = group.name;
  const cards = group.drivers.flatMap((d) => {
    const card = cardFor(d);
    return card !== undefined && canActOn(card) ? [card] : [];
  });
  const openCards = cards.filter((c) => c.status === "needs_you" || c.status === "skipped");
  const explainedBy = group.explainedBy;
  const state = groupState(group.drivers.map((d) => stateOf(d)));

  return (
    <div className="flex flex-col">
      <article aria-label={name} className="flex flex-col gap-5 rounded-t-card border border-border bg-surface p-6 shadow-card">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <h3 className="min-w-0 text-xl font-bold tracking-tight text-text">{name}</h3>
          <div className="flex flex-wrap items-center gap-2">
            {group.confidence !== null && <ConfidenceBadge confidence={group.confidence} />}
            <StatusPill status={state} />
            {(cards.length > 0 || canReview) && (
              <DriverActions
                cards={cards}
                name={name}
                editing={editing}
                onEdit={() => {
                  setEditing(true);
                }}
                onChangeSheet={() => {
                  setSheetOpen(true);
                }}
              />
            )}
          </div>
        </div>

        <div className="grid gap-x-10 gap-y-5 xl:grid-cols-[minmax(0,1fr)_minmax(0,24rem)]">
          <div className="flex flex-col gap-4">
            <DriverTree metric={name} parts={partNames} factors={explainedBy} outside={group.outside} />
            {partNames.length > 0 && (
              <Line label="Made up of:">
                <span className="inline-flex flex-wrap items-center gap-x-3 gap-y-1">
                  <span>{partNames.join(" × ")}</span>
                  <AddsUp addsUp={group.addsUp} />
                </span>
              </Line>
            )}
            {explainedBy.length > 0 && (
              <Line label="What moves it:">
                When {name} goes up or down, it is mostly because of:{" "}
                {explainedBy.map((d) => `${d.name} (${shareWords(d.share)})`).join(", ")}.
              </Line>
            )}
            {group.comparedWith.length > 0 && (
              <Line label="How we check it:">
                We compare {name} with {listWords(group.comparedWith.map((b, i) => (i === 0 ? BENCHMARK_TEXT[b] : `with ${BENCHMARK_TEXT[b]}`)))}.
              </Line>
            )}
            {group.outside.length > 0 && <Line label="Things outside your data we'll watch:">{group.outside.join(", ")}</Line>}
            {partNames.length === 0 && explainedBy.length === 0 && group.comparedWith.length === 0 && group.outside.length === 0 && (
              <p className="text-sm text-text-2">We haven&apos;t found what drives this number yet.</p>
            )}
          </div>
          <DriverBars metricName={name} dimensions={explainedBy} />
        </div>

        {editing && openCards.length > 0 && (
          <ChangeEditor
            onCancel={() => {
              setEditing(false);
            }}
            onSave={(note) => {
              for (const c of openCards) act(c.id, { action: "edit", proposal: note });
              setEditing(false);
            }}
          />
        )}
      </article>
      <section aria-label={`How to explain ${name}`} className="flex flex-col gap-4 rounded-b-card border border-t-0 border-border bg-surface px-6 py-3">
        <Button
          variant="ghost"
          icon={BookOpen}
          iconAfter={sheetOpen ? ChevronUp : ChevronDown}
          className="h-8 self-start px-2.5"
          aria-expanded={sheetOpen}
          aria-controls={sheetId}
          onClick={() => {
            setSheetOpen((open) => !open);
          }}
        >
          How to explain this metric
        </Button>
        {sheetOpen && (
          <div id={sheetId}>
            <RcaSheetPanel metricId={group.metricId} />
          </div>
        )}
      </section>
    </div>
  );
}

/** Spec Screen 5, Tab 6 (B4.5): per metric, what it is made of, what explains it, and what it is compared with. */
export function DriversPanel() {
  const drivers = useModelDrivers();
  const metrics = useModelMetrics();
  const searchId = useId();
  const [search, setSearch] = useState("");

  const names = useMemo(() => new Map((metrics.data ?? []).map((m) => [m.id, metricName(m)])), [metrics.data]);
  const needle = search.trim().toLowerCase();
  const all = useMemo(() => drivers.data ?? [], [drivers.data]);
  const groups = useMemo(() => groupDrivers(all), [all]);
  const shown = useMemo(
    () => (needle === "" ? groups : groups.filter((g) => g.name.toLowerCase().includes(needle))),
    [groups, needle],
  );

  if (drivers.isPending) return <TabSkeleton label="Loading what drives your numbers…" />;
  if (drivers.isError) {
    return (
      <Alert
        tone="err"
        role="alert"
        title="We couldn't load what drives your numbers."
        actions={
          <Button
            variant="secondary"
            icon={RotateCw}
            onClick={() => {
              void drivers.refetch();
            }}
          >
            Retry
          </Button>
        }
      >
        <p>Check your connection and try again. Nothing you changed is lost.</p>
      </Alert>
    );
  }

  if (all.length === 0) {
    return (
      <div className="rounded-card border border-border bg-surface">
        <EmptyState icon={ChartNoAxesColumn} message="We haven't found what drives your numbers yet." />
      </div>
    );
  }

  return (
    <div className="flex flex-col gap-4">
      {groups.length >= SEARCH_FROM && (
        <div className="flex justify-end">
          <div className="relative w-full max-w-xs">
            <label htmlFor={searchId} className="sr-only">
              Search metrics
            </label>
            <Search
              aria-hidden="true"
              className="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-muted"
              strokeWidth={1.75}
            />
            <input
              id={searchId}
              type="search"
              value={search}
              maxLength={200}
              placeholder="Search metrics…"
              autoComplete="off"
              className={`${inputClass} border-border-strong pl-9`}
              onChange={(e) => {
                setSearch(e.target.value);
              }}
            />
          </div>
        </div>
      )}
      {shown.map((group) => (
        <DriverCard
          key={group.key}
          group={group}
          partNames={group.madeOf.flatMap((id) => {
            const part = names.get(id);
            return part === undefined ? [] : [part];
          })}
        />
      ))}
      {shown.length === 0 && (
        <div className="rounded-card border border-border bg-surface">
          <EmptyState icon={Search} message="No metrics match your search." />
        </div>
      )}
    </div>
  );
}
