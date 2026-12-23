import { CheckCheck, ChevronDown, ChevronRight, EyeOff, Search, SearchX, ShieldCheck, ListChecks, Wrench, X } from "lucide-react";
import { useId, useMemo, useState, type ReactNode } from "react";
import { Button } from "../../../components/Button";
import { Checkbox } from "../../../components/Checkbox";
import { EmptyState } from "../../../components/EmptyState";
import { StatusPill } from "../../../components/StatusPill";
import { inputClass } from "../../../components/inputStyles";
import {
  columnsOf,
  fieldRole,
  fieldRoleLabel,
  fixText,
  isOpen,
  isTable,
  looksLike,
  looseColumns,
  piiAction,
  plural,
  sortForTab,
  synonyms,
  type Card,
} from "./cards";
import { AddDataProblem, AddFact, AddPersonalData, AddTerm, AddValueMeaning, type AddContext } from "./AddItems";
import { PiiChoice } from "./PiiChoice";
import { ReviewCard } from "./ReviewCard";
import { useReview } from "./reviewContext";

type PanelProps = {
  cards: readonly Card[];
  /** "Confirm all high-confidence" for this tab; undefined when there is nothing to confirm. */
  onConfirmHigh?: (() => void) | undefined;
  /** Lets the user add their own items here; undefined when their role cannot (or read-only). */
  add?: AddContext | undefined;
  /** Data problems: "Save all" for every open problem; undefined when there is none. */
  onSaveAll?: (() => void) | undefined;
};

/** The tab's intro line with "Confirm all high-confidence" on the right (spec 5.5). */
function PanelHeader({ intro, onConfirmHigh, children }: { intro: string; onConfirmHigh?: (() => void) | undefined; children?: ReactNode }) {
  return (
    <div className="flex flex-wrap items-center justify-between gap-3">
      <p className="text-sm text-muted">{intro}</p>
      <div className="flex flex-wrap items-center gap-2">
        {children}
        {onConfirmHigh !== undefined && (
          <Button variant="secondary" icon={CheckCheck} className="h-9" onClick={onConfirmHigh}>
            Confirm all high-confidence
          </Button>
        )}
      </div>
    </div>
  );
}

function SearchBox({ label, value, onChange }: { label: string; value: string; onChange: (value: string) => void }) {
  const id = useId();
  return (
    <div className="relative">
      <label htmlFor={id} className="sr-only">
        {label}
      </label>
      <Search aria-hidden="true" className="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-muted" strokeWidth={1.75} />
      <input
        id={id}
        type="search"
        value={value}
        maxLength={200}
        placeholder={`${label}…`}
        autoComplete="off"
        spellCheck={false}
        className={`${inputClass} border-border-strong pl-9`}
        onChange={(e) => { onChange(e.target.value); }}
      />
    </div>
  );
}

function matches(card: Card, needle: string, technical: boolean): boolean {
  if (needle === "") return true;
  const text = [card.title, card.proposal ?? "", technical ? (card.technical_name ?? "") : "", ...synonyms(card)]
    .join(" ")
    .toLowerCase();
  return text.includes(needle.toLowerCase());
}

/** A tab's search: the query, its box, and the cards that match (name, meaning, words). */
function useCardSearch(cards: readonly Card[], label: string) {
  const { showTechnical } = useReview();
  const [q, setQ] = useState("");
  const needle = q.trim();
  const shown = useMemo(() => cards.filter((c) => matches(c, needle, showTechnical)), [cards, needle, showTechnical]);
  const box = cards.length > 0 ? <SearchBox label={label} value={q} onChange={setQ} /> : null;
  const none = cards.length > 0 && shown.length === 0 ? <EmptyState icon={SearchX} message={`Nothing matches “${needle}”.`} /> : null;
  return { shown, box, none };
}

/* Tab 1 · Your business */

export function BusinessPanel({ cards, onConfirmHigh, add }: PanelProps) {
  const all = sortForTab(cards);
  const { shown: sorted, box, none } = useCardSearch(all, "Search business facts");
  return (
    <div className="flex flex-col gap-4">
      <PanelHeader intro="What we found about your business. We show only facts backed by your data." onConfirmHigh={onConfirmHigh} />
      {box}
      {none}
      {all.length === 0 ? (
        <EmptyState icon={ListChecks} message="We didn't find anything to check about your business." />
      ) : (
        sorted.map((card) => <ReviewCard key={card.id} card={card} mode="browse" selectable />)
      )}
      {add !== undefined && <AddFact add={add} />}
    </div>
  );
}

/* Tab 2 · Tables & columns */

function ColumnRow({ column }: { column: Card }) {
  const [open, setOpen] = useState(false);
  const role = fieldRoleLabel(fieldRole(column));
  return (
    <li className="flex flex-col gap-2 py-2">
      <div className="grid grid-cols-[minmax(0,10rem)_minmax(0,1fr)_5.5rem_auto] items-center gap-3 text-sm max-lg:grid-cols-[minmax(0,1fr)_auto]">
        <span className="truncate font-medium text-text">{column.title}</span>
        <span className="truncate text-muted max-lg:hidden">{column.proposal}</span>
        <span className="text-text-2 max-lg:hidden">{role ?? "Not set"}</span>
        <div className="flex items-center justify-end gap-2">
          <StatusPill status={column.status} />
          <button
            type="button"
            aria-expanded={open}
            aria-label={`${open ? "Close" : "Review"} column ${column.title}`}
            className="rounded px-1.5 py-0.5 text-sm font-medium text-brand-text hover:bg-brand-soft"
            onClick={() => { setOpen(!open); }}
          >
            {open ? "Close" : isOpen(column) ? "Review" : "Change"}
          </button>
        </div>
      </div>
      {open && <ReviewCard card={column} mode="browse" />}
    </li>
  );
}

function TableCard({ table, columns }: { table: Card; columns: readonly Card[] }) {
  const { canAct, readOnly, confirmColumns } = useReview();
  const [open, setOpen] = useState(false);
  const listId = useId();
  const waiting = columns.filter(isOpen).length;
  // The table is already answered (or auto-approved): its open columns can be confirmed at once.
  const tableDone = table.status !== "needs_you" && table.status !== "skipped";
  const canConfirmColumns =
    confirmColumns !== undefined && tableDone && waiting > 0 && !readOnly && columns.some((c) => isOpen(c) && canAct(c));
  return (
    <ReviewCard card={table} mode="browse" selectable>
      {columns.length > 0 && (
        <div className="flex flex-col gap-1">
          <button
            type="button"
            aria-expanded={open}
            aria-controls={listId}
            className="inline-flex w-fit items-center gap-1.5 text-sm font-medium text-text-2 hover:text-text"
            onClick={() => { setOpen(!open); }}
          >
            {open ? <ChevronDown aria-hidden="true" className="size-4" /> : <ChevronRight aria-hidden="true" className="size-4" />}
            Columns ({columns.length})
            {waiting > 0 && <span className="font-normal text-warn">· {plural(waiting, "column")} need you</span>}
          </button>
          {canConfirmColumns && (
            <Button
              variant="secondary"
              icon={CheckCheck}
              className="h-8 w-fit"
              onClick={() => { confirmColumns(table); }}
            >
              {`Confirm all ${plural(waiting, "column")}`}
            </Button>
          )}
          {open && (
            <ul id={listId} aria-label={`Columns of ${table.title}`} className="divide-y divide-border border-t border-border">
              {sortForTab(columns).map((column) => (
                <ColumnRow key={column.id} column={column} />
              ))}
            </ul>
          )}
        </div>
      )}
    </ReviewCard>
  );
}

export function TablesPanel({ cards, onConfirmHigh, add }: PanelProps) {
  const { showTechnical } = useReview();
  const [q, setQ] = useState("");
  const tables = useMemo(() => sortForTab(cards.filter(isTable)), [cards]);
  const loose = useMemo(
    () => looseColumns(cards).filter((c) => matches(c, q, showTechnical)),
    [cards, q, showTechnical],
  );
  const shown = tables.filter(
    (t) => matches(t, q, showTechnical) || columnsOf(t, cards).some((c) => matches(c, q, showTechnical)),
  );
  return (
    <div className="flex flex-col gap-4">
      <PanelHeader intro="Every table you chose, with the names we gave it. Open a table to check its columns." onConfirmHigh={onConfirmHigh} />
      <SearchBox label="Search tables and columns" value={q} onChange={setQ} />
      {add !== undefined && <AddValueMeaning add={add} />}
      {shown.length === 0 ? (
        q.trim() === "" ? (
          loose.length === 0 && <EmptyState icon={SearchX} message="No tables to check." />
        ) : (
          <EmptyState icon={SearchX} message={`No tables match “${q}”.`} action={<Button variant="secondary" onClick={() => { setQ(""); }}>Clear search</Button>} />
        )
      ) : (
        shown.map((table) => <TableCard key={table.id} table={table} columns={columnsOf(table, cards)} />)
      )}
      {loose.length > 0 && (
        <section aria-label="Other columns" className="flex flex-col gap-2 rounded-card border border-border bg-surface p-5">
          <h3 className="text-base font-semibold text-text">Other columns</h3>
          <ul aria-label="Other columns" className="divide-y divide-border border-t border-border">
            {sortForTab(loose).map((column) => (
              <ColumnRow key={column.id} column={column} />
            ))}
          </ul>
        </section>
      )}
    </div>
  );
}

/* Tab 3 · Personal data */

/** Desktop: five columns. Narrower screens: name and "looks like" together, then the choice. */
const PRIVACY_GRID =
  "grid grid-cols-[1.5rem_minmax(0,1fr)_auto] gap-4 xl:grid-cols-[1.5rem_minmax(0,1.4fr)_minmax(0,1fr)_11rem_12rem]";

function PrivacyRow({ card }: { card: Card }) {
  const { act, canAct, readOnly, openEvidence, showTechnical, isSelected, toggleSelected } = useReview();
  const allowed = canAct(card) && !readOnly;
  const looks = looksLike(card) ?? "Personal data";
  return (
    <article aria-label={card.title} data-kind="privacy" className={`${PRIVACY_GRID} items-start px-4 py-4`}>
      <div className="pt-0.5">
        {allowed && card.status === "needs_you" && (
          <Checkbox aria-label={`Select ${card.title}`} checked={isSelected(card.id)} onChange={() => { toggleSelected(card.id); }} />
        )}
      </div>
      <div className="min-w-0">
        <h3 className="text-sm font-medium text-text">{card.title}</h3>
        {showTechnical && card.technical_name !== null && (
          <p className="mt-0.5 font-mono text-xs wrap-break-word text-muted">{card.technical_name}</p>
        )}
        <p className="mt-1 text-sm text-text-2 xl:hidden">Looks like: {looks}</p>
        {card.waiting_for !== null && <p className="mt-1 text-xs text-muted">Waiting for {card.waiting_for.name}</p>}
        <button
          type="button"
          className="mt-1 text-xs font-medium text-brand-text underline-offset-2 hover:underline"
          onClick={() => { openEvidence(card); }}
        >
          Why we think this
        </button>
      </div>
      <p className="hidden text-sm text-text-2 xl:block">{looks}</p>
      <div className="flex items-start gap-3 xl:contents">
        <PiiChoice card={card} compact />
        <div className="flex w-48 flex-wrap items-center justify-end gap-2 pt-1 xl:w-auto xl:pt-0">
          <StatusPill status={card.status} />
          {allowed && card.status === "needs_you" && (
            <Button variant="secondary" className="h-8 px-3" onClick={() => { act(card.id, { action: "confirm" }); }}>
              Confirm
            </Button>
          )}
          {allowed && (card.status === "confirmed" || card.status === "rejected") && (
            <Button variant="ghost" className="h-8 px-2.5" onClick={() => { act(card.id, { action: "undo" }); }}>
              Undo
            </Button>
          )}
        </div>
      </div>
    </article>
  );
}

export function PrivacyPanel({ cards, onConfirmHigh, add }: PanelProps) {
  const { act, canAct, readOnly } = useReview();
  const { shown: sorted, box, none } = useCardSearch(sortForTab(cards), "Search personal data");
  const allHidden = cards.every((c) => piiAction(c) === "hide");
  const allowed = cards.some((c) => canAct(c)) && !readOnly;
  return (
    <div className="flex flex-col gap-4">
      <PanelHeader intro="Personal data we found. It stays hidden unless you choose otherwise." onConfirmHigh={onConfirmHigh}>
        {cards.length > 0 && (
          <button
            type="button"
            aria-pressed={allHidden}
            disabled={!allowed}
            className={`inline-flex h-9 items-center gap-2 rounded-card border px-3 text-sm font-medium transition-colors duration-150 disabled:cursor-not-allowed disabled:opacity-60 ${
              allHidden ? "border-ok-border bg-ok-bg text-ok" : "border-border-strong bg-surface text-text-2 hover:bg-hover"
            }`}
            onClick={() => {
              for (const card of cards) {
                if (piiAction(card) !== "hide" && canAct(card)) act(card.id, { action: "edit", pii_action: "hide" });
              }
            }}
          >
            {allHidden ? <ShieldCheck aria-hidden="true" className="size-4" strokeWidth={1.75} /> : <EyeOff aria-hidden="true" className="size-4" strokeWidth={1.75} />}
            Hide all personal data
            <span className="font-normal text-muted">(default)</span>
          </button>
        )}
      </PanelHeader>
      {box}
      {none}
      {!readOnly && !allowed && cards.length > 0 && (
        <p className="text-sm text-muted">Only a data owner or admin can change personal data.</p>
      )}
      {cards.length === 0 ? (
        <EmptyState icon={ShieldCheck} message="No personal data found." />
      ) : (
        <div className="rounded-card border border-border bg-surface">
          <div className="hidden grid-cols-[1.5rem_minmax(0,1.4fr)_minmax(0,1fr)_11rem_12rem] gap-4 border-b border-border px-4 py-2 eyebrow xl:grid">
            <span />
            <span>Column</span>
            <span>Looks like</span>
            <span>What we&apos;ll do</span>
            <span />
          </div>
          <div className="divide-y divide-border">
            {sorted.map((card) => (
              <PrivacyRow key={card.id} card={card} />
            ))}
          </div>
        </div>
      )}
      {add !== undefined && <AddPersonalData add={add} />}
    </div>
  );
}

/* Tab 4 · Data problems */

export function ProblemsPanel({ cards, add, onSaveAll }: PanelProps) {
  const all = sortForTab(cards);
  const { shown: sorted, box, none } = useCardSearch(all, "Search data problems");
  return (
    <div className="flex flex-col gap-4">
      <PanelHeader intro="Only problems that change your numbers are listed. Minor ones are fixed automatically.">
        {onSaveAll !== undefined && (
          <Button variant="secondary" icon={CheckCheck} className="h-9" onClick={onSaveAll}>
            Save all
          </Button>
        )}
      </PanelHeader>
      <p className="flex items-center gap-2 rounded-card border border-info-border bg-info-bg px-3 py-2 text-sm text-text-2">
        <ShieldCheck aria-hidden="true" className="size-4 shrink-0 text-info" strokeWidth={1.75} />
        Saving keeps a note of the problem for answering questions and applies the fix shown in our model. Your database is never changed.
      </p>
      {box}
      {none}
      {all.length === 0 ? (
        <EmptyState icon={Wrench} message="No data problems found." />
      ) : (
        sorted.map((card) => {
          const affects = card.impact?.affects.length ?? 0;
          const fix = fixText(card);
          return (
            <ReviewCard
              key={card.id}
              card={card}
              mode="browse"
              selectable
              aside={affects > 0 ? <span className="text-xs font-medium text-warn">Affects {plural(affects, "metric")}</span> : undefined}
            >
              {fix !== null && <p className="text-sm font-medium text-text">Fix: {fix}</p>}
            </ReviewCard>
          );
        })
      )}
      {add !== undefined && <AddDataProblem add={add} />}
    </div>
  );
}

/* Tab 5 · Terms */

function SynonymTags({ card }: { card: Card }) {
  const { act, canAct, readOnly } = useReview();
  const id = useId();
  const [text, setText] = useState("");
  const list = synonyms(card);
  const allowed = canAct(card) && !readOnly;
  const save = (next: string[]) => {
    act(card.id, { action: "edit", synonyms: next });
  };
  const commit = () => {
    const word = text.trim();
    if (word !== "" && !list.some((w) => w.toLowerCase() === word.toLowerCase())) save([...list, word]);
    setText("");
  };
  return (
    <div className="flex flex-wrap items-center gap-1.5 text-sm">
      <span className="text-muted">People also say:</span>
      {list.length === 0 && !allowed && <span className="text-muted">nothing yet</span>}
      {list.map((word) => (
        <span key={word} className="inline-flex items-center gap-1 rounded-full border border-border bg-subtle py-0.5 pr-1 pl-2.5 text-xs text-text-2">
          {word}
          {allowed && (
            <button
              type="button"
              aria-label={`Remove ${word}`}
              className="rounded-full p-0.5 text-muted hover:bg-hover hover:text-text"
              onClick={() => { save(list.filter((w) => w !== word)); }}
            >
              <X aria-hidden="true" className="size-3" strokeWidth={2} />
            </button>
          )}
        </span>
      ))}
      {allowed && (
        <>
          <label htmlFor={id} className="sr-only">
            {`Add a synonym for ${card.title}`}
          </label>
          <input
            id={id}
            value={text}
            maxLength={60}
            placeholder="Add a word…"
            className="h-7 w-32 rounded-full border border-dashed border-border-strong bg-surface px-3 text-xs text-text outline-none focus:border-brand"
            onChange={(e) => { setText(e.target.value); }}
            onKeyDown={(e) => {
              if (e.key !== "Enter") return;
              e.preventDefault();
              commit();
            }}
            // clicking away keeps the word too: it used to be lost unless Enter was pressed
            onBlur={commit}
          />
          {text.trim() !== "" && (
            <button
              type="button"
              className="h-7 rounded-full border border-border bg-surface px-3 text-xs font-medium text-brand hover:bg-hover"
              // mousedown keeps focus logic simple: the input's blur would commit first anyway
              onMouseDown={(e) => { e.preventDefault(); }}
              onClick={commit}
            >
              Add
            </button>
          )}
        </>
      )}
    </div>
  );
}

export function TermsPanel({ cards, onConfirmHigh, add }: PanelProps) {
  const all = sortForTab(cards);
  const { shown: sorted, box, none } = useCardSearch(all, "Search terms and what people also say");
  return (
    <div className="flex flex-col gap-4">
      <PanelHeader intro="Abbreviations and words used in your data, with the meanings we found." onConfirmHigh={onConfirmHigh} />
      {box}
      {none}
      {all.length === 0 ? (
        <EmptyState icon={ListChecks} message="We didn't find any terms to check." />
      ) : (
        sorted.map((card) => (
          <ReviewCard key={card.id} card={card} mode="browse" selectable>
            {card.confidence === "low" && isOpen(card) && (
              <p className="text-sm font-medium text-warn">We weren&apos;t sure — please check</p>
            )}
            <SynonymTags card={card} />
          </ReviewCard>
        ))
      )}
      {add !== undefined && <AddTerm add={add} />}
    </div>
  );
}

/* Tab 6 · Auto-approved */

export function AutoPanel({ cards }: PanelProps) {
  const { showTechnical } = useReview();
  const [q, setQ] = useState("");
  const shown = cards.filter((c) => matches(c, q.trim(), showTechnical));
  return (
    <div className="flex flex-col gap-4">
      <PanelHeader intro={plural(cards.length, "item")} />
      <p className="-mt-2 text-sm text-muted">Everything we approved automatically. Nothing is hidden: change anything that looks wrong.</p>
      <SearchBox label="Search auto-approved items" value={q} onChange={setQ} />
      {shown.length === 0 ? (
        <EmptyState icon={SearchX} message={q.trim() === "" ? "Nothing was approved automatically." : `Nothing matches “${q.trim()}”.`} />
      ) : (
        <div className="flex flex-col gap-2">
          {shown.map((card) => (
            <ReviewCard key={card.id} card={card} mode="browse" showSection />
          ))}
        </div>
      )}
    </div>
  );
}
