import {
  createColumnHelper,
  createSortedRowModel,
  rowSortingFeature,
  sortFn_alphanumeric,
  sortFn_basic,
  tableFeatures,
  useTable,
  type Row,
  type SortingState,
} from "@tanstack/react-table";
import { measureElement, useWindowVirtualizer } from "@tanstack/react-virtual";
import { ArrowDown, ArrowUp, ArrowUpDown, ChevronRight, Eye, TriangleAlert, X } from "lucide-react";
import { useEffect, useRef, useState, useSyncExternalStore, type ReactNode } from "react";
import type { Schemas } from "../../../api/client";
import { Checkbox } from "../../../components/Checkbox";
import { Drawer } from "../../../components/Drawer";
import { ColumnsPanel } from "./ColumnsPanel";
import { formatCount, formatDay, formatRelative } from "./format";

type Table = Schemas["CatalogTable"];
type Column = Schemas["CatalogColumn"];

/** Lists longer than this (rows) draw only what is on screen. */
const VIRTUAL_FROM = 400;
const COPY_CLASSES = new Set<Schemas["TriageClass"]>(["backup", "duplicate", "test", "temp", "staging"]);

const features = tableFeatures({
  rowSortingFeature,
  sortedRowModel: createSortedRowModel(),
  sortFns: { alphanumeric: sortFn_alphanumeric, basic: sortFn_basic },
});

const helper = createColumnHelper<typeof features, Table>();
const columns = helper.columns([
  helper.accessor("table_name", { id: "table_name", header: "Table", sortFn: "alphanumeric" }),
  helper.accessor((t) => t.row_count ?? undefined, {
    id: "row_count",
    header: "Rows",
    sortFn: "basic",
    sortUndefined: "last",
    sortDescFirst: false,
  }),
  helper.accessor((t) => (t.last_modified === null ? undefined : Date.parse(t.last_modified)), {
    id: "last_modified",
    header: "Last updated",
    sortFn: "basic",
    sortUndefined: "last",
    sortDescFirst: false,
  }),
  helper.accessor("reason", { id: "reason", header: "Why", enableSorting: false }),
]);

const getRowId = (t: Table) => t.id;
const isPhone = () => typeof window.matchMedia === "function" && window.matchMedia("(max-width: 767px)").matches;
function subscribePhone(update: () => void) {
  if (typeof window.matchMedia !== "function") return () => undefined;
  const query = window.matchMedia("(max-width: 767px)");
  query.addEventListener("change", update);
  return () => { query.removeEventListener("change", update); };
}

/** A copy that can double count when used next to its original. */
function isCopy(table: Table): boolean {
  return table.duplicate_of !== null || (table.triage_class !== null && COPY_CLASSES.has(table.triage_class));
}

type Entry = Row<typeof features, Table>;

type TablesTableProps = {
  items: Table[];
  readOnly: boolean;
  now: number;
  isSelected: (table: Table) => boolean;
  onTick: (tables: readonly Table[], selected: boolean) => void;
  copyName: (tableId: string) => string | null;
  isColumnSelected: (column: Column) => boolean;
  onColumnTick: (column: Column, selected: boolean) => void;
};

const TH = "md:sticky md:top-14 z-10 border-b border-border bg-subtle px-3 py-2.5 text-left text-xs font-medium text-muted";

function SortIcon({ sorted }: { sorted: false | "asc" | "desc" }) {
  const Icon = sorted === "asc" ? ArrowUp : sorted === "desc" ? ArrowDown : ArrowUpDown;
  return <Icon aria-hidden="true" className={`size-3.5 ${sorted === false ? "text-faint" : "text-text-2"}`} strokeWidth={1.75} />;
}

export function TablesTable(props: TablesTableProps) {
  const { items, readOnly, now, isSelected, onTick, copyName } = props;
  const [sorting, setSorting] = useState<SortingState>([]);
  const [filter, setFilter] = useState<"All" | "Selected" | "Unselected">("All");
  const [active, setActive] = useState<string | null>(null);
  const opener = useRef<HTMLButtonElement | null>(null);
  const closeButton = useRef<HTMLButtonElement>(null);
  const phone = useSyncExternalStore(subscribePhone, isPhone);
  const filtered = filter === "All" ? items : items.filter((t) => isSelected(t) === (filter === "Selected"));
  const inspected = filtered.find((t) => t.id === active);
  const close = () => {
    setActive(null);
    opener.current?.focus();
  };
  useEffect(() => {
    if (active !== null && !phone) {
      // The narrower list can reflow above the chosen row.
      const trigger = opener.current;
      const rect = trigger?.getBoundingClientRect();
      if (rect && (rect.top < 100 || rect.bottom > window.innerHeight - 100)) {
        trigger?.scrollIntoView({ block: "center" });
      }
      closeButton.current?.focus({ preventScroll: true });
    }
  }, [active, phone]);
  const [tbody, setTbody] = useState<HTMLTableSectionElement | null>(null);

  const table = useTable({
    features,
    columns,
    data: filtered,
    getRowId,
    state: { sorting },
    onSortingChange: setSorting,
    enableSortingRemoval: true,
  });

  const entries = table.getRowModel().rows;
  const virtual = entries.length > VIRTUAL_FROM;
  const scrollMargin = virtual && tbody !== null ? tbody.getBoundingClientRect().top + window.scrollY : 0;
  const virtualizer = useWindowVirtualizer({
    count: entries.length,
    estimateSize: () => 64,
    getItemKey: (i) => entries[i]?.id ?? i,
    overscan: 12,
    // A row that reports no height (not laid out yet) keeps its estimate.
    measureElement: (element, entry, instance) => {
      const size = measureElement(element, entry, instance);
      return size > 0 ? size : 64;
    },
    scrollMargin,
    enabled: virtual,
  });

  const visible = virtual ? virtualizer.getVirtualItems() : null;
  const first = visible?.[0];
  const last = visible?.[visible.length - 1];
  const padTop = first === undefined ? 0 : first.start - scrollMargin;
  const padBottom = last === undefined ? 0 : virtualizer.getTotalSize() - (last.end - scrollMargin);
  const shown: { entry: Entry; index: number }[] =
    visible === null
      ? entries.map((entry, index) => ({ entry, index }))
      : visible.flatMap((item) => {
          const entry = entries[item.index];
          return entry === undefined ? [] : [{ entry, index: item.index }];
        });

  const allSelected = filtered.length > 0 && filtered.every(isSelected);
  const someSelected = filtered.some(isSelected);

  const renderRow = (entry: Entry, index: number): ReactNode => {
    const measure = virtual ? virtualizer.measureElement : undefined;
    const t = entry.original;
    const selected = isSelected(t);
    const open = inspected?.id === t.id;
    const original = t.duplicate_of === null ? null : copyName(t.duplicate_of);
    const warning = selected && isCopy(t) && (
      <p className="mt-1.5 flex items-start gap-1.5 text-xs text-warn">
        <TriangleAlert aria-hidden="true" className="mt-px size-3.5 shrink-0" />
        {`This looks like a copy of ${original ?? "another table"}. Using both can double count.`}
      </p>
    );
    return (
      <tr
        key={entry.id}
        ref={measure}
        data-index={index}
        className={`[&>td]:border-b [&>td]:border-border align-top ${open ? "bg-brand-soft" : ""} transition-colors duration-150 hover:bg-subtle ${selected ? "" : "text-muted"}`}
      >
        <td className="py-3 pr-1 pl-4 md:@max-[680px]:row-span-3">
          <Checkbox
            aria-label={`Use ${t.table_name}`}
            checked={selected}
            disabled={readOnly}
            className="mt-0.5"
            onChange={(e) => {
              onTick([t], e.target.checked);
            }}
          />
        </td>
        <td className="py-2.5 pr-3 md:@max-[680px]:col-span-2 md:@max-[680px]:border-none md:@max-[680px]:pb-1">
            <button
              type="button"
              aria-expanded={open}
              aria-label={`${open ? "Hide" : "Show"} columns of ${t.table_name}`}
              onClick={(event) => {
                opener.current = event.currentTarget;
                setActive(open ? null : t.id);
              }}
              className="group flex w-full items-center gap-2 text-left hover:[&_span:first-child]:text-brand"
            >
              <ChevronRight aria-hidden="true" className={`size-4 shrink-0 text-brand transition-transform group-hover:translate-x-0.5 ${open ? "translate-x-0.5" : ""}`} />
              <span className="min-w-0">
              <span className={`block font-mono text-[13px] leading-5 wrap-anywhere ${selected ? "text-text" : "text-text-2"}`}>
                {t.table_name}
              </span>
              <span className="mt-0.5 flex flex-wrap items-center gap-x-1.5 text-xs text-muted">
                <span className="font-mono">{t.schema_name}</span>
                <span aria-hidden="true">·</span>
                <span>{t.column_count === 1 ? "1 column" : `${formatCount(t.column_count)} columns`}</span>
                {t.object_type !== "table" && (
                  <span className="inline-flex items-center gap-1 rounded border border-border px-1 leading-4">
                    <Eye aria-hidden="true" className="size-3" strokeWidth={1.75} />
                    Saved query
                  </span>
                )}
              </span>
              </span>
            </button>
        </td>
        <td className="px-3 py-3 md:@max-[680px]:border-none md:@max-[680px]:py-0 md:@max-[680px]:pl-6 md:@max-[680px]:text-xs md:@max-[680px]:after:content-['_rows'] text-right text-sm text-text-2 tabular-nums">{formatCount(t.row_count)}</td>
        <td className="px-3 py-3 md:@max-[680px]:border-none md:@max-[680px]:py-0 md:@max-[680px]:text-xs text-sm whitespace-nowrap text-text-2">
          <span title={formatDay(t.last_modified)}>{formatRelative(t.last_modified, now)}</span>
        </td>
        <td className="px-3 py-3 pr-4 text-sm wrap-anywhere md:@max-[680px]:col-span-2 md:@max-[680px]:pt-1 md:@max-[680px]:pl-6 md:@max-[680px]:text-xs">
          <span data-reason className={selected ? "text-text-2" : "text-muted"}>
            {t.reason}
          </span>
          {warning}
        </td>
      </tr>
    );
  };

  const header = table.getHeaderGroups()[0];
  const sortHeader = (id: string, align: "left" | "right" = "left") => {
    const h = header?.headers.find((x) => x.column.id === id);
    if (h === undefined) return null;
    const sorted = h.column.getIsSorted();
    const label = typeof h.column.columnDef.header === "string" ? h.column.columnDef.header : id;
    return (
      <th
        key={id}
        scope="col"
        aria-sort={sorted === "asc" ? "ascending" : sorted === "desc" ? "descending" : "none"}
        className={`${TH} ${align === "right" ? "text-right" : ""}`}
      >
        <button
          type="button"
          onClick={h.column.getToggleSortingHandler()}
          className={`-mx-1 inline-flex items-center gap-1 rounded-card px-1 py-0.5 whitespace-nowrap hover:bg-hover hover:text-text ${align === "right" ? "flex-row-reverse" : ""}`}
        >
          {label}
          <SortIcon sorted={sorted} />
        </button>
      </th>
    );
  };

  const details = inspected && (
    <ColumnsPanel key={inspected.id} table={inspected} tableSelected={isSelected(inspected)} readOnly={readOnly}
      isSelected={props.isColumnSelected} onTick={props.onColumnTick} />
  );
  return (
    <div className="flex w-full min-w-0 items-start gap-4">
      <div className="@container min-w-0 flex-1 rounded-card border border-border bg-surface">
        <div role="group" aria-label="Selection filter" className="flex flex-wrap items-center gap-1 border-b border-border p-2">
          {(["All", "Selected", "Unselected"] as const).map((name) => (
            <button key={name} type="button" aria-pressed={filter === name} onClick={() => {
              setFilter(name);
              setActive(null);
            }} className="rounded-lg px-3 py-2 text-sm text-muted transition-colors hover:bg-hover aria-pressed:bg-brand aria-pressed:font-medium aria-pressed:text-white">
              {name}
            </button>
          ))}
          <span className="ml-auto pr-2 text-xs text-muted tabular-nums">{formatCount(filtered.length)} {filtered.length === 1 ? "table" : "tables"}</span>
        </div>
        <div className="max-md:overflow-x-auto max-md:[&>table]:min-w-[700px]">
          <table aria-label="Tables" className="w-full table-fixed border-separate border-spacing-0 md:@max-[680px]:block md:@max-[680px]:[&_colgroup]:hidden md:@max-[680px]:[&_tbody]:block md:@max-[680px]:[&_thead]:block md:@max-[680px]:[&_thead_tr]:flex md:@max-[680px]:[&_thead_tr]:flex-wrap md:@max-[680px]:[&_thead_tr]:bg-subtle md:@max-[680px]:[&_thead_tr]:border-b md:@max-[680px]:[&_thead_tr]:border-border md:@max-[680px]:[&_thead_th]:border-none md:@max-[680px]:[&_thead_th]:px-2 md:@max-[680px]:[&_thead_th:last-child]:hidden md:@max-[680px]:[&_tbody_tr]:grid md:@max-[680px]:[&_tbody_tr]:grid-cols-[44px_auto_1fr]">
            <colgroup>
              <col className="w-11" />
              <col />
              <col className="w-24 xl:w-28" />
              <col className="w-32" />
              <col className="w-[28%] xl:w-[34%]" />
            </colgroup>
            <thead>
              <tr>
                <th scope="col" className={`${TH} rounded-tl-card pl-4`}>
                  <Checkbox
                    aria-label="Select all tables in this view"
                    checked={allSelected}
                    indeterminate={someSelected && !allSelected}
                    disabled={readOnly || filtered.length === 0}
                    onChange={() => {
                      onTick(filtered, !allSelected);
                    }}
                  />
                </th>
                {sortHeader("table_name")}
                {sortHeader("row_count", "right")}
                {sortHeader("last_modified")}
                <th scope="col" className={`${TH} rounded-tr-card`}>
                  Why
                </th>
              </tr>
            </thead>
            <tbody ref={setTbody}>
              {padTop > 0 && (
                <tr aria-hidden="true">
                  <td colSpan={5} style={{ height: padTop }} />
                </tr>
              )}
              {shown.map(({ entry, index }) => renderRow(entry, index))}
              {padBottom > 0 && (
                <tr aria-hidden="true">
                  <td colSpan={5} style={{ height: padBottom }} />
                </tr>
              )}
            </tbody>
          </table>
        </div>
        {filtered.length === 0 && <p className="p-6 text-sm text-muted">No tables match this filter in the current view.</p>}
      </div>
      {inspected && (phone ? (
        <Drawer title="Columns" subtitle={inspected.table_name} onClose={close}>{details}</Drawer>
      ) : (
        <aside aria-label="Column selection" onKeyDown={(event) => {
          if (event.key === "Escape") close();
        }} className="sticky top-16 max-h-[calc(100dvh-10rem)] w-[39%] max-w-[380px] shrink-0 animate-slide-in overflow-y-auto rounded-card border border-border bg-surface p-4 shadow-card">
          <div className="mb-3 flex items-start justify-between gap-2">
            <div className="min-w-0">
              <p className="mb-1 text-xs font-medium text-muted">{inspected.schema_name}</p>
              <h2 className="text-base font-semibold wrap-anywhere">{inspected.table_name}</h2>
            </div>
            <button ref={closeButton} aria-label="Close columns" type="button" onClick={close}
              className="rounded-lg p-2 text-muted hover:bg-hover"><X aria-hidden="true" className="size-4" /></button>
          </div>
          {details}
        </aside>
      ))}
    </div>
  );
}
