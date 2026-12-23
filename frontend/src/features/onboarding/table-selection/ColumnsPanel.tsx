import { measureElement, observeElementRect, useVirtualizer, type Virtualizer } from "@tanstack/react-virtual";
import { RotateCw, Search } from "lucide-react";
import { useId, useRef, useState } from "react";
import type { Schemas } from "../../../api/client";
import { useTableColumns } from "../../../api/onboarding";
import { Button } from "../../../components/Button";
import { Checkbox } from "../../../components/Checkbox";
import { Skeleton } from "../../../components/Skeleton";
import { inputClass } from "../../../components/inputStyles";
import { formatCount } from "./format";

type Column = Schemas["CatalogColumn"];

/** Lists longer than this scroll inside the panel, drawing only the visible rows. */
const VIRTUAL_FROM = 40;
/** Tables with more columns than this get a filter box. */
const FILTER_FROM = 20;
const ROW_PX = 64;
/** Used until the panel has been laid out (and in test browsers that never lay out). */
const FALLBACK_RECT = { width: 720, height: 320 };

const observeRect = (
  instance: Virtualizer<HTMLDivElement, Element>,
  callback: (rect: { width: number; height: number }) => void,
) =>
  observeElementRect(instance, (rect) => {
    callback(rect.height > 0 ? rect : FALLBACK_RECT);
  });

const GRID = "grid grid-cols-[1rem_minmax(0,1fr)_auto] items-center gap-x-2";

type ColumnsPanelProps = {
  table: Schemas["CatalogTable"];
  /** Columns can only be ticked while their table is used. */
  tableSelected: boolean;
  readOnly: boolean;
  isSelected: (column: Column) => boolean;
  onTick: (column: Column, selected: boolean) => void;
};

function ColumnRow({
  column,
  disabled,
  checked,
  onTick,
}: {
  column: Column;
  disabled: boolean;
  checked: boolean;
  onTick: (column: Column, selected: boolean) => void;
}) {
  return (
    <label className={`${GRID} min-h-14 border-b border-border px-3 py-2 text-sm last:border-0 hover:bg-subtle`}>
      <Checkbox
        aria-label={`Use column ${column.column_name}`}
        checked={checked}
        disabled={disabled}
        onChange={(e) => {
          onTick(column, e.target.checked);
        }}
      />
      <span className="font-mono text-xs wrap-anywhere text-text" title={column.column_name}>
        {column.column_name}
      </span>
      <span className="max-w-20 text-xs wrap-anywhere text-muted" title={column.data_type}>
        {column.type_label}
      </span>
      {column.reason && <span className="col-span-2 col-start-2 text-xs wrap-anywhere text-muted">{column.reason}</span>}
    </label>
  );
}

export function ColumnsPanel({ table, tableSelected, readOnly, isSelected, onTick }: ColumnsPanelProps) {
  const columns = useTableColumns(table.id);
  const [filter, setFilter] = useState("");
  const filterId = useId();
  const scrollRef = useRef<HTMLDivElement>(null);

  const all = columns.data ?? [];
  const needle = filter.trim().toLowerCase();
  const shown = needle === "" ? all : all.filter((c) => c.column_name.toLowerCase().includes(needle));
  const virtual = shown.length > VIRTUAL_FROM;

  const virtualizer = useVirtualizer({
    count: shown.length,
    getScrollElement: () => scrollRef.current,
    estimateSize: () => ROW_PX,
    // Use the estimate until a variable-height row has been laid out.
    measureElement: (element, entry, instance) => measureElement(element, entry, instance) || ROW_PX,
    overscan: 8,
    initialRect: FALLBACK_RECT,
    observeElementRect: observeRect,
    enabled: virtual,
  });

  const disabled = readOnly || !tableSelected;
  const label = `Columns of ${table.table_name}`;

  if (columns.isPending) {
    return (
      <div role="region" aria-label={label} className="flex flex-col gap-2 py-1">
        <span role="status" className="sr-only">
          Loading columns…
        </span>
        <Skeleton className="h-5 w-48" />
        <Skeleton className="h-5 w-full" />
        <Skeleton className="h-5 w-full" />
      </div>
    );
  }
  if (columns.isError) {
    return (
      <div role="region" aria-label={label} className="flex flex-wrap items-center gap-3 text-sm text-text-2">
        <span>We couldn&apos;t load the columns of this table.</span>
        <Button
          variant="secondary"
          icon={RotateCw}
          className="h-8"
          onClick={() => {
            void columns.refetch();
          }}
        >
          Retry
        </Button>
      </div>
    );
  }

  return (
    <div role="region" aria-label={label} className="flex flex-col gap-2">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <p className="text-xs text-muted">
          <span className="font-medium text-text-2">{`${formatCount(all.length)} columns`}</span>
          {tableSelected && <span className="ml-2 text-brand">{formatCount(all.filter(isSelected).length)} selected</span>}
          {!tableSelected && !readOnly && (
            <span className="ml-2 text-warn">Tick the table to use its columns.</span>
          )}
        </p>
        {all.length > FILTER_FROM && (
          <div className="relative w-full">
            <label htmlFor={filterId} className="sr-only">
              Filter columns
            </label>
            <Search
              aria-hidden="true"
              className="pointer-events-none absolute top-1/2 left-2.5 size-3.5 -translate-y-1/2 text-muted"
              strokeWidth={1.75}
            />
            <input
              id={filterId}
              type="search"
              value={filter}
              placeholder="Filter columns…"
              maxLength={200}
              className={`${inputClass} h-8 border-border-strong pl-8 text-xs`}
              onChange={(e) => {
                setFilter(e.target.value);
                if (scrollRef.current) scrollRef.current.scrollTop = 0;
              }}
            />
          </div>
        )}
      </div>

      <div className="rounded-card border border-border bg-surface">
        <div className={`${GRID} border-b border-border px-3 py-1.5 text-xs font-medium text-muted`}>
          <span aria-hidden="true" />
          <span>Column</span>
          <span>Type</span>
        </div>
        {shown.length === 0 ? (
          <p className="px-3 py-4 text-sm text-muted">No columns match this filter.</p>
        ) : virtual ? (
          <div ref={scrollRef} className="max-h-[min(52dvh,540px)] overflow-auto">
            <div className="relative" style={{ height: virtualizer.getTotalSize() }}>
              {virtualizer.getVirtualItems().map((item) => {
                const column = shown[item.index];
                if (column === undefined) return null;
                return (
                  <div
                    ref={virtualizer.measureElement}
                    data-index={item.index}
                    key={column.id}
                    className="absolute inset-x-0 top-0"
                    style={{ transform: `translateY(${String(item.start)}px)` }}
                  >
                    <ColumnRow column={column} disabled={disabled} checked={isSelected(column)} onTick={onTick} />
                  </div>
                );
              })}
            </div>
          </div>
        ) : (
          <div className="max-h-[min(52dvh,540px)] overflow-auto">
            {shown.map((column) => (
              <ColumnRow
                key={column.id}
                column={column}
                disabled={disabled}
                checked={isSelected(column)}
                onTick={onTick}
              />
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
