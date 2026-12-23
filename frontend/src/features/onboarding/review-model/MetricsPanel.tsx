import {
  createColumnHelper,
  createSortedRowModel,
  rowSortingFeature,
  sortFn_alphanumeric,
  tableFeatures,
  useTable,
  type SortingState,
} from "@tanstack/react-table";
import { ArrowDown, ArrowUp, ArrowUpDown, Calculator, Pencil, Plus, Search, X } from "lucide-react";
import { useId, useMemo, useState } from "react";
import type { Schemas } from "../../../api/client";
import { Button } from "../../../components/Button";
import { ConfidenceBadge } from "../../../components/ConfidenceBadge";
import { Drawer } from "../../../components/Drawer";
import { EmptyState } from "../../../components/EmptyState";
import { inputClass } from "../../../components/inputStyles";
import { StatusPill } from "../../../components/StatusPill";
import { Tooltip } from "../../../components/Tooltip";
import { ADDITIVITY_TEXT, DIRECTION_TEXT, formatPeriod, formatValue, metricName, ruleEffect } from "./format";
import { ItemActions } from "./ItemActions";
import { useModel } from "./modelContext";
import { Technical } from "./TabStates";
import { TrendChart } from "./TrendChart";
import { useTabActions } from "./tabActions";

type Metric = Schemas["ModelMetric"];
type Rule = Schemas["ModelRule"];

const NEVER_ADD_UP_HINT = "Percentages and ratios can't be added up across zones or months. We recalculate them for each total.";

const features = tableFeatures({
  rowSortingFeature,
  sortedRowModel: createSortedRowModel(),
  sortFns: { alphanumeric: sortFn_alphanumeric },
});
const helper = createColumnHelper<typeof features, Metric>();
const columns = helper.columns([
  helper.accessor((m) => metricName(m), { id: "name", header: "Metric", sortFn: "alphanumeric" }),
]);
const getRowId = (m: Metric) => m.id;

const TH = "border-b border-border bg-subtle px-4 py-2.5 text-left text-xs font-medium text-muted";
const TD = "border-b border-border px-4 py-3 align-top";

function matches(metric: Metric, needle: string): boolean {
  if (needle === "") return true;
  return [metricName(metric), metric.name, metric.description ?? "", metric.unit ?? ""].some((text) =>
    text.toLowerCase().includes(needle),
  );
}

export function NeverAddUpBadge() {
  return (
    <Tooltip content={NEVER_ADD_UP_HINT}>
      {(id) => (
        <span
          tabIndex={0}
          aria-describedby={id}
          className="inline-flex shrink-0 items-center gap-1 rounded-full border border-warn-border bg-warn-bg px-2 py-0.5 text-xs font-medium text-warn"
        >
          <X aria-hidden="true" className="size-3" strokeWidth={2} />
          Never add up
        </span>
      )}
    </Tooltip>
  );
}

type MetricsPanelProps = {
  metrics: Metric[];
  rules: readonly Rule[];
  datasetName: (id: string) => string | null;
  onCreate: () => void;
  onEdit: (metric: Metric) => void;
};

export function MetricsPanel({ metrics, rules, datasetName, onCreate, onEdit }: MetricsPanelProps) {
  const { showTechnical, canEditMetrics, cardFor, canActOn, stateOf } = useModel();
  const searchId = useId();
  const [search, setSearch] = useState("");
  const [sorting, setSorting] = useState<SortingState>([]);
  const [openId, setOpenId] = useState<string | null>(null);

  const needle = search.trim().toLowerCase();
  const shown = useMemo(() => metrics.filter((m) => matches(m, needle)), [metrics, needle]);
  const table = useTable({
    features,
    columns,
    data: shown,
    getRowId,
    state: { sorting },
    onSortingChange: setSorting,
    enableSortingRemoval: true,
  });
  const nameHeader = table.getHeaderGroups()[0]?.headers.find((h) => h.column.id === "name");
  const sorted = nameHeader?.column.getIsSorted() ?? false;
  const SortIcon = sorted === "asc" ? ArrowUp : sorted === "desc" ? ArrowDown : ArrowUpDown;
  const open = openId === null ? undefined : metrics.find((m) => m.id === openId);
  /** Some metric can be confirmed or edited here: the table gets an actions column. */
  const hasActions =
    canEditMetrics ||
    metrics.some((m) => {
      const card = cardFor(m);
      return card !== undefined && canActOn(card);
    });

  const confirmAll = useTabActions();
  const createButton = canEditMetrics && (
    <Button icon={Plus} onClick={onCreate}>
      Create a metric
    </Button>
  );

  if (metrics.length === 0) {
    return (
      <div className="rounded-card border border-border bg-surface">
        <EmptyState
          icon={Calculator}
          message={canEditMetrics ? "No metrics yet. Create the first one." : "No metrics yet."}
          action={createButton}
        />
      </div>
    );
  }

  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-2">
          {confirmAll}
          {createButton}
        </div>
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

      <div className="overflow-x-auto rounded-card border border-border bg-surface">
        <table className="w-full min-w-[600px] border-separate border-spacing-0 wrap-normal max-xl:[&_th]:px-2 max-xl:[&_td]:px-2">
          <caption className="sr-only">Metrics</caption>
          <thead>
            <tr>
              <th
                scope="col"
                className={`${TH} w-[24%] rounded-tl-card`}
                aria-sort={sorted === "asc" ? "ascending" : sorted === "desc" ? "descending" : "none"}
              >
                <button
                  type="button"
                  onClick={nameHeader?.column.getToggleSortingHandler()}
                  className="-mx-1 inline-flex items-center gap-1 rounded-card px-1 py-0.5 hover:bg-hover hover:text-text"
                >
                  Metric
                  <SortIcon aria-hidden="true" className="size-3.5" strokeWidth={1.75} />
                </button>
              </th>
              <th scope="col" className={`${TH} min-w-[128px]`}>
                How it&apos;s calculated
              </th>
              <th scope="col" className={`${TH} w-16 xl:w-24`}>
                Unit
              </th>
              <th scope="col" className={`${TH} w-32 xl:w-40`}>
                Status
              </th>
              {hasActions && (
                <th scope="col" className={`${TH} w-36 rounded-tr-card`}>
                  <span className="sr-only">Actions</span>
                </th>
              )}
            </tr>
          </thead>
          <tbody>
            {table.getRowModel().rows.map((row) => {
              const m = row.original;
              const name = metricName(m);
              return (
                <tr key={row.id} className="hover:bg-subtle">
                  <td className={TD}>
                    <div className="flex flex-col items-start gap-1">
                      <button
                        type="button"
                        onClick={() => {
                          setOpenId(m.id);
                        }}
                        className="text-left text-sm font-medium text-text underline-offset-2 hover:text-brand-text hover:underline"
                      >
                        {name}
                      </button>
                      {showTechnical && <Technical>{m.name}</Technical>}
                      {m.additivity === "non_additive" && <NeverAddUpBadge />}
                    </div>
                  </td>
                  <td className={`${TD} text-sm text-text-2`}>{m.description ?? "—"}</td>
                  <td className={`${TD} text-sm text-text-2`}>{m.unit ?? "—"}</td>
                  <td className={TD}>
                    <div className="flex flex-col items-start gap-1.5">
                      <StatusPill status={stateOf(m)} />
                      {m.confidence !== null && <ConfidenceBadge confidence={m.confidence} />}
                    </div>
                  </td>
                  {hasActions && (
                    <td className={TD}>
                      <div className="flex items-center justify-end gap-1">
                        <ItemActions item={m} name={name} />
                        {canEditMetrics && (
                          <Button
                            variant="ghost"
                            icon={Pencil}
                            className="h-8 px-2!"
                            aria-label={`Edit ${name}`}
                            onClick={() => {
                              onEdit(m);
                            }}
                          />
                        )}
                      </div>
                    </td>
                  )}
                </tr>
              );
            })}
          </tbody>
        </table>
        {shown.length === 0 && (
          <EmptyState icon={Search} message="No metrics match your search." />
        )}
      </div>

      {open !== undefined && (
        <MetricDetails
          metric={open}
          rules={rules}
          datasetName={datasetName}
          canEdit={canEditMetrics}
          showTechnical={showTechnical}
          onClose={() => {
            setOpenId(null);
          }}
          onEdit={() => {
            setOpenId(null);
            onEdit(open);
          }}
        />
      )}
    </div>
  );
}

type MetricDetailsProps = {
  metric: Metric;
  rules: readonly Rule[];
  datasetName: (id: string) => string | null;
  canEdit: boolean;
  showTechnical: boolean;
  onClose: () => void;
  onEdit: () => void;
};

function Fact({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="flex flex-col gap-1">
      <dt className="text-xs font-medium text-muted">{label}</dt>
      <dd className="text-sm text-text">{children}</dd>
    </div>
  );
}

/** Spec Tab 2: the metric's definition, rules, a recent value with its trend, and "adds up?". */
function MetricDetails({ metric, rules, datasetName, canEdit, showTechnical, onClose, onEdit }: MetricDetailsProps) {
  const { cardFor, canActOn, stateOf } = useModel();
  const used = rules.filter((r) => metric.rule_ids.includes(r.id));
  const card = cardFor(metric);
  const canAct = card !== undefined && canActOn(card);
  return (
    <Drawer title={metricName(metric)} onClose={onClose}>
      <div className="flex flex-col gap-6">
        <div className="flex flex-wrap items-center gap-2">
          {metric.confidence !== null && <ConfidenceBadge confidence={metric.confidence} />}
          <StatusPill status={stateOf(metric)} />
          {metric.additivity === "non_additive" && <NeverAddUpBadge />}
        </div>
        <p className="text-base text-text">{metric.description ?? "No description yet."}</p>
        <dl className="grid grid-cols-2 gap-4">
          <Fact label="Unit">{metric.unit ?? "—"}</Fact>
          <Fact label="Better when">
            {metric.desired_direction === null ? "Not set" : DIRECTION_TEXT[metric.desired_direction]}
          </Fact>
          {metric.latest !== null && (
            <Fact label={`Value for ${formatPeriod(metric.latest.period)}`}>
              <span className="text-lg font-semibold tabular-nums">{formatValue(metric.latest.value, metric.unit)}</span>
            </Fact>
          )}
        </dl>
        <TrendChart trend={metric.trend} unit={metric.unit} />
        <div className="flex flex-col gap-1">
          <h3 className="text-xs font-medium text-muted">Can be added up across zones?</h3>
          <p className="text-sm text-text">
            {metric.additivity === null ? "Not decided yet." : ADDITIVITY_TEXT[metric.additivity]}
          </p>
        </div>
        <div className="flex flex-col gap-2">
          <h3 className="text-xs font-medium text-muted">Business rules it uses</h3>
          {used.length === 0 ? (
            <p className="text-sm text-text-2">None.</p>
          ) : (
            <ul className="flex flex-col gap-2">
              {used.map((rule) => {
                const effect = ruleEffect(rule, datasetName(rule.dataset_id));
                return (
                  <li key={rule.id} aria-label={rule.name} className="rounded-card border border-border px-3 py-2">
                    <p className="text-sm font-medium text-text">{rule.name}</p>
                    <p className="text-xs text-muted">{effect ?? rule.description}</p>
                  </li>
                );
              })}
            </ul>
          )}
        </div>
        {showTechnical && (
          <p>
            <Technical>{`${metric.name} · ${metric.metric_type}${metric.additivity === null ? "" : ` · ${metric.additivity}`}`}</Technical>
          </p>
        )}
        {(canEdit || canAct) && (
          <div className="flex flex-wrap items-center gap-2 border-t border-border pt-4">
            <ItemActions item={metric} name={metricName(metric)} look="buttons" />
            {canEdit && (
              <Button variant="secondary" icon={Pencil} className="h-9" onClick={onEdit}>
                Edit
              </Button>
            )}
          </div>
        )}
      </div>
    </Drawer>
  );
}
