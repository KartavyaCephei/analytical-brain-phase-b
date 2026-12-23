import { useState } from "react";
import { Check } from "lucide-react";
import type { Schemas } from "../../../api/client";
import { useCatalogTables, useTableColumns } from "../../../api/onboarding";
import { names } from "../../../mocks/analysisData";

type Table = Schemas["CatalogTable"];
const readable = (name: string) =>
  name.replaceAll("_", " ").replace(/\b\w/g, (c) => c.toUpperCase());
const title = (table: Table) =>
  ((import.meta.env.MODE === "mocks" || import.meta.env.MODE === "test") &&
    names.get(table.table_name)) ||
  readable(table.table_name);
const source = (table: Table) =>
  [table.schema_name, table.table_name].filter(Boolean).join(".");
const stats = (table: Table) =>
  (table.row_count?.toLocaleString("en-US") ?? "Unknown") +
  " rows · " +
  String(table.column_count) +
  " columns";

function Fields({ table }: { table: Table }) {
  const { data, isError } = useTableColumns(table.id, true);
  return (
    <>
      <h3 className="text-xl font-semibold wrap-anywhere">{title(table)}</h3>
      <code className="text-xs wrap-anywhere text-muted">{source(table)}</code>
      <p className="my-2 text-sm">{stats(table)}</p>
      <p className="text-sm text-muted">{table.reason}</p>
      {!data ? (
        <p className="mt-6">
          {isError ? "Couldn’t load fields." : "Loading fields…"}
        </p>
      ) : (
        <>
          <h4 className="mt-6 border-b border-border pb-2 text-sm font-semibold">
            {data.filter((c) => c.selected).length} of {data.length} fields
            selected
          </h4>
          {data.map((c) => (
            <div
              key={c.id}
              className="flex items-start gap-3 border-b border-border py-3 text-sm"
            >
              <div className="min-w-0 flex-1 wrap-anywhere">
                <code>{c.column_name}</code>
                <div className="text-xs text-muted">
                  {c.type_label}
                  {c.reason && " · " + c.reason}
                </div>
                <div className="mt-1 flex flex-wrap gap-x-4 gap-y-1 text-xs tabular-nums">
                  {c.strategy && <span>Method · {c.strategy}</span>}
                  {c.distinct_count != null && (
                    <span>
                      {c.distinct_is_approx && "≈"}
                      {c.distinct_count.toLocaleString()} distinct
                    </span>
                  )}
                  {c.null_pct != null && (
                    <span>{c.null_pct.toFixed(2)}% null</span>
                  )}
                  {c.empty_pct != null && (
                    <span>{c.empty_pct.toFixed(2)}% empty</span>
                  )}
                  {!c.strategy &&
                    c.distinct_count == null &&
                    c.null_pct == null &&
                    c.empty_pct == null && (
                      <span className="text-muted">No measurements yet</span>
                    )}
                </div>
              </div>
              <span className="flex items-center gap-1 text-xs">
                {c.selected ? (
                  <>
                    <Check className="size-4" />
                    Selected
                  </>
                ) : (
                  "Excluded"
                )}
              </span>
            </div>
          ))}
        </>
      )}
    </>
  );
}

function CatalogRow({ table }: { table: Table }) {
  const [open, setOpen] = useState(false);
  return (
    <details
      className="border-b border-border py-3"
      onToggle={(e) => {
        setOpen(e.currentTarget.open);
      }}
    >
      <summary className="cursor-pointer text-sm font-medium wrap-anywhere">
        {title(table)}{" "}
        <span className="ml-2 rounded bg-subtle px-2 py-1 text-xs">
          {table.selected ? "Selected" : "Excluded"}
        </span>
        <code className="ml-2 text-xs text-muted">{source(table)}</code>
        <span className="mt-1 block text-xs font-normal text-muted sm:float-right">
          {stats(table)}
        </span>
        <span className="mt-1 block text-xs font-normal text-muted">
          {[table.business_area, table.reason].filter(Boolean).join(" · ")}
        </span>
      </summary>
      {open && (
        <div className="mt-3 rounded-lg bg-page p-4">
          <Fields table={table} />
        </div>
      )}
    </details>
  );
}

export function InlineCatalog() {
  const { data, isError, refetch } = useCatalogTables(
    {
      view: "all",
      q: "",
      groupBy: "business_area",
    },
    true,
  );
  const [query, setQuery] = useState("");
  const tables = data?.items ?? [];
  const matches = tables.filter((t) =>
    [title(t), source(t), t.business_area, t.reason]
      .join(" ")
      .toLowerCase()
      .includes(query.trim().toLowerCase()),
  );
  return (
    <div>
      <div className="flex flex-wrap items-center justify-between gap-2 py-3">
        <h3 className="font-semibold">
          Tables · {data?.selected_count ?? 0} of {tables.length} selected
        </h3>
        <input
          className="rounded-lg border border-border px-3 py-2 text-sm"
          type="search"
          aria-label="Filter analysis tables"
          placeholder="Find a table or business area"
          value={query}
          onChange={(e) => {
            setQuery(e.target.value);
          }}
        />
      </div>
      {isError ? (
        <button
          onClick={() => {
            void refetch();
          }}
        >
          Retry loading tables
        </button>
      ) : !data ? (
        "Loading tables…"
      ) : !matches.length ? (
        "No matching tables."
      ) : (
        matches.map((t) => <CatalogRow key={t.id} table={t} />)
      )}
    </div>
  );
}
