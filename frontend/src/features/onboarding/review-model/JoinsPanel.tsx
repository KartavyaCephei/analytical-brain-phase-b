import { ListSearch } from "../../../components/ListSearch";
import { matches } from "../../../components/matches";
import {
  createColumnHelper,
  createSortedRowModel,
  rowSortingFeature,
  sortFn_alphanumeric,
  tableFeatures,
  useTable,
  type SortingState,
} from "@tanstack/react-table";
import { ArrowDown, ArrowUp, ArrowUpDown, List, Network, Plus, Share2, TriangleAlert } from "lucide-react";
import { createContext, useCallback, useContext, useState, type ReactNode } from "react";
import type { Schemas } from "../../../api/client";
import { Button } from "../../../components/Button";
import { ConfidenceBadge } from "../../../components/ConfidenceBadge";
import { EmptyState } from "../../../components/EmptyState";
import { StatusPill } from "../../../components/StatusPill";
import { formatPct } from "./format";
import { ItemActions } from "./ItemActions";
import { JoinEditor } from "./JoinEditor";
import { JoinsDiagram } from "./JoinsDiagram";
import { useModel } from "./modelContext";
import { Technical } from "./TabStates";
import { useTabActions } from "./tabActions";

type Join = Schemas["ModelJoin"];
type View = "diagram" | "list";

const RISK_TEXT = "Totals would be counted twice. We'll keep these separate unless you tell us otherwise.";

const title = (j: Join) => `${j.from_name} → ${j.to_name}`;

export function RiskBadge() {
  return (
    <span className="inline-flex shrink-0 items-center gap-1 rounded-full border border-err-border bg-err-bg px-2 py-0.5 text-xs font-medium text-err">
      <TriangleAlert aria-hidden="true" className="size-3" strokeWidth={2} />
      Double counting risk
    </span>
  );
}

function matchText(j: Join): string | null {
  return j.match_pct === null ? null : `${formatPct(j.match_pct)} match`;
}

/** Opens the connection editor for a join (set by JoinsPanel when the user may edit). */
const EditJoin = createContext<((join: Join) => void) | null>(null);

/** Keep separate / Change for a risky connection (spec Tab 4), ✓ / ✕ for the others; Edit always. */
function JoinActions({ join }: { join: Join }) {
  const edit = useContext(EditJoin);
  return (
    <ItemActions
      item={join}
      name={title(join)}
      look={join.fan_out_risk ? "risk" : "icons"}
      onEdit={
        edit === null
          ? undefined
          : () => {
              edit(join);
            }
      }
      changeForm={
        edit === null
          ? undefined
          : (reasons, close) => (
              <JoinEditor join={join} title="What should change?" onClose={close}>
                {reasons}
              </JoinEditor>
            )
      }
    />
  );
}

/** One connection in words (spec Tab 4 list card). */
export function ConnectionCard({ join, selected = false }: { join: Join; selected?: boolean }) {
  const { showTechnical, stateOf } = useModel();
  const risky = join.fan_out_risk;
  return (
    <article
      aria-label={title(join)}
      className={`flex flex-col gap-3 rounded-card border bg-surface p-5 ${
        risky ? "border-err-border" : selected ? "border-brand" : "border-border"
      }`}
    >
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="flex min-w-0 flex-col gap-0.5">
          <h3 className="text-lg font-semibold tracking-tight text-text">{title(join)}</h3>
          {showTechnical && join.cardinality !== null && <Technical>{join.cardinality}</Technical>}
        </div>
        <div className="flex items-center gap-2">
          {risky ? <RiskBadge /> : join.confidence !== null && <ConfidenceBadge confidence={join.confidence} />}
          <StatusPill status={stateOf(join)} />
        </div>
      </div>
      {risky ? (
        <p className="text-sm text-text-2">{`${join.description} ${RISK_TEXT}`}</p>
      ) : (
        <div className="flex flex-col gap-1 text-sm text-text-2">
          <p>{join.description}</p>
          {join.match_pct !== null && (
            <p className="text-muted">{`${formatPct(join.match_pct)} of ${join.from_name} rows match ${join.to_name}.`}</p>
          )}
        </div>
      )}
      <div className="flex justify-end">
        <JoinActions join={join} />
      </div>
    </article>
  );
}

const features = tableFeatures({
  rowSortingFeature,
  sortedRowModel: createSortedRowModel(),
  sortFns: { alphanumeric: sortFn_alphanumeric },
});
const helper = createColumnHelper<typeof features, Join>();
const columns = helper.columns([helper.accessor((j) => title(j), { id: "connection", header: "Connection", sortFn: "alphanumeric" })]);
const getRowId = (j: Join) => j.id;

const TH = "border-b border-border bg-subtle px-4 py-2.5 text-left text-xs font-medium text-muted";
const TD = "border-b border-border px-4 py-3 align-top";

function JoinsList({ joins }: { joins: Join[] }) {
  const { showTechnical, stateOf } = useModel();
  const [sorting, setSorting] = useState<SortingState>([]);
  const table = useTable({ features, columns, data: joins, getRowId, state: { sorting }, onSortingChange: setSorting, enableSortingRemoval: true });
  const header = table.getHeaderGroups()[0]?.headers.find((h) => h.column.id === "connection");
  const sorted = header?.column.getIsSorted() ?? false;
  const SortIcon = sorted === "asc" ? ArrowUp : sorted === "desc" ? ArrowDown : ArrowUpDown;

  return (
    <div className="overflow-x-auto rounded-card border border-border bg-surface">
      <table className="w-full min-w-[680px] border-separate border-spacing-0">
        <caption className="sr-only">How tables connect</caption>
        <thead>
          <tr>
            <th
              scope="col"
              className={`${TH} w-[24%] rounded-tl-card`}
              aria-sort={sorted === "asc" ? "ascending" : sorted === "desc" ? "descending" : "none"}
            >
              <button
                type="button"
                onClick={header?.column.getToggleSortingHandler()}
                className="-mx-1 inline-flex items-center gap-1 rounded-card px-1 py-0.5 hover:bg-hover hover:text-text"
              >
                Connection
                <SortIcon aria-hidden="true" className="size-3.5" strokeWidth={1.75} />
              </button>
            </th>
            <th scope="col" className={TH}>
              How they connect
            </th>
            <th scope="col" className={`${TH} w-44`}>
              Status
            </th>
            <th scope="col" className={`${TH} w-28 rounded-tr-card`}>
              <span className="sr-only">Actions</span>
            </th>
          </tr>
        </thead>
        <tbody>
          {table.getRowModel().rows.map((row) => {
            const j = row.original;
            return (
              <tr key={row.id} className={j.fan_out_risk ? "bg-err-bg/40" : "hover:bg-subtle"}>
                <td className={TD}>
                  <div className="flex flex-col gap-1">
                    <span className="text-sm font-medium text-text">{title(j)}</span>
                    {matchText(j) !== null && <span className="text-xs text-muted tabular-nums">{matchText(j)}</span>}
                    {showTechnical && j.cardinality !== null && <Technical>{j.cardinality}</Technical>}
                  </div>
                </td>
                <td className={`${TD} text-sm text-text-2`}>
                  {j.fan_out_risk ? (
                    <div className="flex flex-col gap-2">
                      <p>{`${j.description} ${RISK_TEXT}`}</p>
                      <JoinActions join={j} />
                    </div>
                  ) : (
                    j.description
                  )}
                </td>
                <td className={TD}>
                  <div className="flex flex-col items-start gap-1.5">
                    {j.fan_out_risk ? <RiskBadge /> : j.confidence !== null && <ConfidenceBadge confidence={j.confidence} />}
                    <StatusPill status={stateOf(j)} />
                  </div>
                </td>
                <td className={TD}>{!j.fan_out_risk && <JoinActions join={j} />}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

function ViewToggle({ view, onChange }: { view: View; onChange: (view: View) => void }) {
  const options: { value: View; label: string; Icon: typeof Network }[] = [
    { value: "diagram", label: "Diagram", Icon: Share2 },
    { value: "list", label: "List", Icon: List },
  ];
  return (
    <div role="radiogroup" aria-label="Show connections as" className="inline-flex rounded-card border border-border-strong bg-surface p-0.5">
      {options.map(({ value, label, Icon }) => {
        const active = value === view;
        return (
          <button
            key={value}
            type="button"
            role="radio"
            aria-checked={active}
            tabIndex={active ? 0 : -1}
            onClick={() => {
              onChange(value);
            }}
            onKeyDown={(e) => {
              if (e.key === "ArrowRight" || e.key === "ArrowLeft") {
                e.preventDefault();
                const next = value === "diagram" ? "list" : "diagram";
                onChange(next);
                const group = e.currentTarget.parentElement;
                requestAnimationFrame(() => {
                  group?.querySelector<HTMLElement>('[aria-checked="true"]')?.focus();
                });
              }
            }}
            className={`inline-flex h-8 items-center gap-1.5 rounded-[6px] px-3 text-sm font-medium ${
              active ? "bg-brand-soft text-brand-text" : "text-text-2 hover:bg-hover"
            }`}
          >
            <Icon aria-hidden="true" className="size-4" strokeWidth={1.75} />
            {label}
          </button>
        );
      })}
    </div>
  );
}

/** Spec Tab 4 (B3.7): a diagram or a list of how the tables connect. */
export function JoinsPanel({ joins }: { joins: Join[] }) {
  const { canReview } = useModel();
  // undefined: closed; null: adding a connection; a join: changing it.
  const [editing, setEditing] = useState<Join | null | undefined>(undefined);
  // The table clicked in the diagram: a new connection starts from it.
  const [tableId, setTableId] = useState<string | null>(null);
  const editor =
    editing === undefined ? null : (
      <JoinEditor
        join={editing}
        startTableId={tableId}
        onClose={() => {
          setEditing(undefined);
        }}
      />
    );
  const addButton = canReview && (
    <Button
      icon={Plus}
      className="h-9"
      onClick={() => {
        setEditing(null);
      }}
    >
      Add connection
    </Button>
  );
  return (
    <EditJoin.Provider value={canReview ? setEditing : null}>
      <JoinsContent joins={joins} addButton={addButton} onSelectTable={setTableId} />
      {editor}
    </EditJoin.Provider>
  );
}

function JoinsContent({ joins, addButton, onSelectTable }: {
  joins: Join[];
  addButton: ReactNode;
  onSelectTable: (datasetId: string | null) => void;
}) {
  const [view, setView] = useState<View>("diagram");
  const confirmAll = useTabActions();
  const [search, setSearch] = useState("");
  const found = joins.filter((j) => matches(search, j.from_name, j.to_name, ...j.from_columns, ...j.to_columns));
  const firstRisk = found.find((j) => j.fan_out_risk);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const select = useCallback((id: string) => {
    setSelectedId(id);
  }, []);

  if (joins.length === 0) {
    return (
      <div className="flex flex-col gap-4">
        <div className="rounded-card border border-border bg-surface">
          <EmptyState icon={Network} message="We didn't find any connections between your tables." />
        </div>
        {addButton !== false && <div>{addButton}</div>}
      </div>
    );
  }

  const risky = joins.filter((j) => j.fan_out_risk);
  const selected = found.find((j) => j.id === selectedId) ?? (firstRisk === undefined ? found[0] : undefined);
  const cards = [...risky.filter((j) => found.includes(j)), ...(selected !== undefined && !selected.fan_out_risk ? [selected] : [])];

  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <p className="text-sm text-text-2">
          {risky.length > 0
            ? `${String(joins.length)} connections · ${String(risky.length)} with a double counting risk`
            : `${String(joins.length)} connections`}
        </p>
        <div className="flex flex-wrap items-center gap-2">
          {confirmAll}
          {addButton}
          <ViewToggle
            view={view}
            onChange={(next) => {
              // The list shows no clicked table, so nothing is carried over.
              onSelectTable(null);
              setView(next);
            }}
          />
        </div>
      </div>
      <ListSearch label="Search connections" value={search} onChange={setSearch} shown={found.length} total={joins.length} />
      {found.length === 0 ? null : view === "diagram" ? (
        <>
          <JoinsDiagram joins={found} selectedId={selected?.id ?? null} onSelect={select} onSelectTable={onSelectTable} />
          <p className="text-xs text-muted">Click a table to center it, double-click to zoom in, or select a line for connection details. Use Fit view to see the whole model.</p>
          <div className="grid gap-4 lg:grid-cols-2">
            {cards.map((j) => (
              <ConnectionCard key={j.id} join={j} selected={j.id === selected?.id} />
            ))}
          </div>
        </>
      ) : (
        <JoinsList joins={found} />
      )}
    </div>
  );
}
