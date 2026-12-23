import { useQueryClient } from "@tanstack/react-query";
import { ArrowLeft, ArrowRight, Check, CloudOff, Info, RotateCw, Search, SearchX, TableProperties } from "lucide-react";
import { useCallback, useEffect, useId, useState } from "react";
import { useNavigate } from "react-router";
import { useCan } from "../../../api/auth";
import { ApiError, type Schemas } from "../../../api/client";
import {
  catalogTablesKey,
  statusKey,
  submitReview,
  useCatalogTables,
  useRecommendedCount,
  useStatus,
} from "../../../api/onboarding";
import { Alert } from "../../../components/Alert";
import { Button } from "../../../components/Button";
import { EmptyState } from "../../../components/EmptyState";
import { Select, type SelectOption } from "../../../components/Select";
import { Skeleton } from "../../../components/Skeleton";
import { Spinner } from "../../../components/Spinner";
import { Toast } from "../../../components/Toast";
import { Tooltip } from "../../../components/Tooltip";
import { useToast } from "../../../components/useToast";
import { inputClass } from "../../../components/inputStyles";
import { Page } from "../../../shell/Page";
import { routeForStage } from "../../../shell/steps";
import { FORBIDDEN_MESSAGE, isForbidden } from "../../auth/permissions";
import { formatCount } from "./format";
import { TablesTable } from "./TablesTable";
import { useAutoSave, type SaveStatus } from "./useAutoSave";

type Table = Schemas["CatalogTable"];
type Column = Schemas["CatalogColumn"];
type View = Schemas["TableView"];

const VIEWS: readonly (SelectOption & { value: View })[] = [
  { value: "recommended", label: "Recommended" },
  { value: "all", label: "All" },
  { value: "not_selected", label: "Not selected" },
  { value: "backups", label: "Backups" },
  { value: "duplicates", label: "Duplicates" },
  { value: "empty", label: "Empty" },
];
/** Stages before Review 1; anything after it means Review 1 was submitted. */
const BEFORE_REVIEW_1 = new Set<Schemas["OnboardingStage"]>(["company", "connection", "review_1"]);
const SEARCH_PAUSE_MS = 250;
/** While the first scan is still running, ask again every few seconds (for up to 5 minutes). */
const SCAN_POLL_MS = 3000;
const SCAN_WAIT_MS = 5 * 60 * 1000;
const ROLE_READ_ONLY = "Only an admin or data owner can choose tables.";

const isView = (value: string): value is View => VIEWS.some((v) => v.value === value);

function SaveState({ status, onRetry }: { status: SaveStatus; onRetry: () => void }) {
  if (status === "saving") {
    return (
      <span className="inline-flex items-center gap-1.5 text-muted">
        <Spinner className="size-3.5" />
        Saving…
      </span>
    );
  }
  if (status === "failed") {
    return (
      <span className="inline-flex items-center gap-1.5 font-medium text-warn">
        <CloudOff aria-hidden="true" className="size-3.5" strokeWidth={1.75} />
        <span>Not saved</span>
        <button
          type="button"
          onClick={onRetry}
          aria-label="Retry saving"
          className="rounded px-1 font-medium text-brand-text underline-offset-2 hover:underline"
        >
          Retry
        </button>
      </span>
    );
  }
  return (
    <span className="inline-flex items-center gap-1.5 text-muted">
      <Check aria-hidden="true" className="size-3.5 text-ok" strokeWidth={2} />
      All changes saved
    </span>
  );
}

function LoadingTables() {
  return (
    <div className="flex flex-col gap-3 p-4">
      <span role="status" className="sr-only">
        Loading your tables…
      </span>
      <Skeleton className="h-6 w-56" />
      {Array.from({ length: 8 }, (_, i) => (
        <div key={i} className="flex items-center gap-4">
          <Skeleton className="size-4" />
          <Skeleton className="h-5 flex-1" />
          <Skeleton className="h-5 w-20" />
          <Skeleton className="h-5 w-24" />
          <Skeleton className="h-5 w-1/3" />
        </div>
      ))}
    </div>
  );
}

function submitErrorText(error: unknown): string {
  if (isForbidden(error)) return FORBIDDEN_MESSAGE;
  if (error instanceof ApiError) {
    if (error.code === "nothing_selected") return "Select at least 1 table to continue.";
    if (error.code === "not_at_review") return "This step is not open right now. Reload the page to see where you are.";
    if (error.code === "no_run") return "Onboarding has not started yet. Connect your database first.";
    if (error.isNetwork) return "Check your connection and try again.";
  }
  return "Please try again in a minute.";
}

export function TableSelectionScreen() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const status = useStatus();
  const toast = useToast();
  const searchId = useId();
  const viewId = useId();
  const zeroHintId = useId();

  const [searchText, setSearchText] = useState("");
  const [q, setQ] = useState("");
  const [view, setView] = useState<View>("recommended");
  const [tableTicks, setTableTicks] = useState<Record<string, boolean>>({});
  const [columnTicks, setColumnTicks] = useState<Record<string, boolean>>({});
  const [submitting, setSubmitting] = useState(false);
  const [submitError, setSubmitError] = useState<string | null>(null);
  const [now] = useState(() => Date.now());

  const tables = useCatalogTables({ view, groupBy: "business_area", q });
  const counts = useRecommendedCount();

  const showToast = toast.show;
  const onSaved = useCallback(() => {
    showToast("Saved");
    void queryClient.invalidateQueries({
      queryKey: catalogTablesKey,
      predicate: (query) => query.queryKey[2] !== "recommended-count",
    });
  }, [queryClient, showToast]);
  const autosave = useAutoSave(onSaved);

  useEffect(() => {
    const text = searchText.trim();
    if (text === q) return;
    const timer = window.setTimeout(() => {
      setQ(text);
    }, SEARCH_PAUSE_MS);
    return () => {
      window.clearTimeout(timer);
    };
  }, [searchText, q]);

  const stage = status.data?.stage;
  const submitted = stage !== undefined && !BEFORE_REVIEW_1.has(stage);
  // Choosing tables and submitting Review 1 need the same roles (admin, data owner).
  const canSelect = useCan("select_tables");
  const canSubmit = useCan("review_tables");
  const canChoose = canSelect && canSubmit;
  const roleReadOnly = !submitted && !canChoose;
  const readOnly = submitted || !canChoose;
  const page = tables.data;

  const isSelected = useCallback((t: Table) => tableTicks[t.id] ?? t.selected, [tableTicks]);
  const isColumnSelected = useCallback((c: Column) => columnTicks[c.id] ?? c.selected, [columnTicks]);

  // Preserve the server's full selection count, including tables outside this view.
  const selectedCount = page === undefined ? 0 : page.items.reduce(
    (count, table) => count + Number(isSelected(table)) - Number(table.selected),
    page.selected_count,
  );

  // Names of every table seen so far, for "This looks like a copy of sales_orders".
  const copyName = useCallback(
    (id: string): string | null => {
      for (const [, data] of queryClient.getQueriesData({ queryKey: catalogTablesKey })) {
        if (typeof data === "object" && data !== null && "items" in data) {
          const found = (data as Schemas["CatalogTablePage"]).items.find((t) => t.id === id);
          if (found !== undefined) return found.table_name;
        }
      }
      return null;
    },
    [queryClient],
  );

  const tick = (list: readonly Table[], selected: boolean) => {
    const changed = list.filter((t) => isSelected(t) !== selected);
    if (changed.length === 0) return;
    setTableTicks((old) => ({ ...old, ...Object.fromEntries(changed.map((t) => [t.id, selected])) }));
    autosave.queue(changed.map((t) => ({ kind: "table", id: t.id, selected })));
  };

  const tickColumn = (column: Column, selected: boolean) => {
    setColumnTicks((old) => ({ ...old, [column.id]: selected }));
    autosave.queue([{ kind: "column", id: column.id, selected }]);
  };

  const clearSearch = () => {
    setSearchText("");
    setQ("");
  };

  const submit = async () => {
    setSubmitError(null);
    setSubmitting(true);
    const saved = await autosave.saveAll();
    if (!saved) {
      setSubmitting(false);
      return;
    }
    try {
      await submitReview(1);
      await queryClient.invalidateQueries({ queryKey: statusKey });
      void navigate("/onboarding/working");
    } catch (error) {
      setSubmitError(submitErrorText(error));
      setSubmitting(false);
    }
  };

  const found = page?.tables_found ?? counts.data?.found;
  // Right after connecting, the scan is still running: the list is empty until it finishes.
  const scanning = !submitted && page !== undefined && page.tables_found === 0 && q === "";
  useEffect(() => {
    if (!scanning) return;
    const started = Date.now();
    const timer = window.setInterval(() => {
      if (Date.now() - started > SCAN_WAIT_MS) {
        window.clearInterval(timer);
        return;
      }
      void queryClient.invalidateQueries({ queryKey: catalogTablesKey });
    }, SCAN_POLL_MS);
    return () => {
      window.clearInterval(timer);
    };
  }, [scanning, queryClient]);
  const subtitle =
    counts.data === undefined || scanning
      ? "We're reading your list of tables."
      : `We found ${formatCount(counts.data.found)} tables. We've selected ${formatCount(counts.data.recommended)} that look useful.`;
  const none = page !== undefined && selectedCount === 0;

  let content;
  if (tables.isPending) {
    content = <LoadingTables />;
  } else if (scanning) {
    content = (
      <div className="flex flex-col">
        <p className="px-4 pt-4 text-sm text-muted">Looking for your tables…</p>
        <LoadingTables />
      </div>
    );
  } else if (tables.isError) {
    content = (
      <div className="p-4">
        <Alert
          tone="err"
          role="alert"
          title="We couldn't load your tables. Check your connection and try again."
          actions={
            <Button
              variant="secondary"
              icon={RotateCw}
              onClick={() => {
                void tables.refetch();
              }}
            >
              Retry
            </Button>
          }
        />
      </div>
    );
  } else if (tables.data.items.length === 0) {
    content =
      q !== "" ? (
        <EmptyState
          icon={SearchX}
          message={`No tables match “${q}”.`}
          action={
            <Button variant="secondary" onClick={clearSearch}>
              Clear search
            </Button>
          }
        />
      ) : (
        <EmptyState
          icon={TableProperties}
          message="No tables in this view."
          action={
            view === "all" ? undefined : (
              <Button
                variant="secondary"
                onClick={() => {
                  setView("all");
                }}
              >
                Show all tables
              </Button>
            )
          }
        />
      );
  } else {
    content = (
      <TablesTable
        key={[view, q].join(":")}
        items={tables.data.items}
        readOnly={readOnly}
        now={now}
        isSelected={isSelected}
        onTick={tick}
        copyName={copyName}
        isColumnSelected={isColumnSelected}
        onColumnTick={tickColumn}
      />
    );
  }

  return (
    <Page scene="choose-data"
      signal={selectedCount}
      title="Choose your data"
      subtitle={subtitle}
      width="wide"
      footer={
        <>
          <Button
            variant="secondary"
            icon={ArrowLeft}
            onClick={() => {
              void navigate("/onboarding/connect");
            }}
          >
            Back
          </Button>
          <div className="flex min-w-0 items-center gap-4">
            <div className="flex flex-col items-end text-sm">
              {page !== undefined && found !== undefined && !scanning && (
                <span className="font-medium text-text tabular-nums">
                  {`${formatCount(selectedCount)} of ${formatCount(found)} selected`}
                </span>
              )}
              {none && !readOnly ? (
                <span id={zeroHintId} className="text-xs text-warn">
                  Select at least 1 table to continue.
                </span>
              ) : (
                !readOnly && (
                  <span className="text-xs">
                    <SaveState
                      status={autosave.status}
                      onRetry={() => {
                        void autosave.saveAll();
                      }}
                    />
                  </span>
                )
              )}
            </div>
            {roleReadOnly ? (
              <Tooltip content={ROLE_READ_ONLY}>
                {(id) => (
                  <Button iconAfter={ArrowRight} disabled aria-describedby={id}>
                    Use these tables
                  </Button>
                )}
              </Tooltip>
            ) : submitted ? (
              <Button
                iconAfter={ArrowRight}
                onClick={() => {
                  void navigate(routeForStage(stage));
                }}
              >
                Continue
              </Button>
            ) : (
              <Button
                iconAfter={ArrowRight}
                disabled={page === undefined || none}
                aria-describedby={none ? zeroHintId : undefined}
                loading={submitting}
                loadingLabel="Saving…"
                onClick={() => {
                  void submit();
                }}
              >
                Use these tables
              </Button>
            )}
          </div>
        </>
      }
    >

      {autosave.status === "failed" && autosave.forbidden && (
        <Alert tone="err" role="alert" title={FORBIDDEN_MESSAGE} />
      )}
      {autosave.status === "failed" && !autosave.forbidden && (
        <Alert
          tone="warn"
          role="alert"
          title="We couldn't save your last changes."
          actions={
            <Button
              variant="secondary"
              icon={RotateCw}
              onClick={() => {
                void autosave.saveAll();
              }}
            >
              Retry
            </Button>
          }
        >
          <p>Your ticks are kept on this page but are not saved yet. Everything else still works.</p>
        </Alert>
      )}
      {submitError !== null && (
        <Alert tone="err" role="alert" title="We couldn't submit your choice.">
          <p>{submitError}</p>
        </Alert>
      )}
      {roleReadOnly && <Alert tone="info" title={ROLE_READ_ONLY} />}

      <div className="flex items-center gap-3 max-sm:flex-wrap">
        <div className="relative min-w-0 flex-1 max-sm:basis-full">
          <label htmlFor={searchId} className="sr-only">
            Search tables and columns
          </label>
          <Search
            aria-hidden="true"
            className="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-muted"
            strokeWidth={1.75}
          />
          <input
            id={searchId}
            type="search"
            value={searchText}
            maxLength={200}
            placeholder="Search tables and columns…"
            autoComplete="off"
            spellCheck={false}
            className={`${inputClass} border-border-strong pr-9 pl-9`}
            onChange={(e) => {
              setSearchText(e.target.value);
            }}
          />
          {tables.isFetching && !tables.isPending && (
            <span className="absolute top-1/2 right-3 -translate-y-1/2 text-muted">
              <Spinner className="size-4" />
            </span>
          )}
        </div>
        <div className="flex flex-wrap gap-3">
          <div className="flex items-center gap-2">
            <label htmlFor={viewId} className="text-sm font-medium whitespace-nowrap text-text-2">
              View
            </label>
            <Select
              control={{ id: viewId, describedBy: undefined, invalid: false }}
              options={VIEWS}
              value={view}
              className="w-40"
              onChange={(e) => {
                if (isView(e.target.value)) setView(e.target.value);
              }}
            />
          </div>
        </div>
      </div>

      <div className="min-w-0">
        {content}
        {!readOnly && page !== undefined && page.items.length > 0 && (
          <p className="flex items-center gap-2 border-t border-border px-4 py-3 text-xs text-muted">
            <Info aria-hidden="true" className="size-3.5 shrink-0" strokeWidth={1.75} />
            Not selected but useful? Just tick it. Choose a table name to see its columns.
          </p>
        )}
      </div>

      <Toast toast={toast.toast} onHide={toast.hide} />
    </Page>
  );
}
