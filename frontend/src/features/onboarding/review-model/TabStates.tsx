import type { UseQueryResult } from "@tanstack/react-query";
import { RotateCw } from "lucide-react";
import type { ReactNode } from "react";
import { Alert } from "../../../components/Alert";
import { Button } from "../../../components/Button";
import { Skeleton } from "../../../components/Skeleton";

/** A tab's grey placeholders, shaped like rows (spec section 17). */
export function TabSkeleton({ label, rows = 4 }: { label: string; rows?: number }) {
  return (
    <div className="flex flex-col gap-3 rounded-card border border-border bg-surface p-5">
      <span role="status" className="sr-only">
        {label}
      </span>
      <Skeleton className="h-5 w-48" />
      {Array.from({ length: rows }, (_, i) => (
        <div key={i} className="flex items-center gap-4">
          <Skeleton className="h-4 w-1/4" />
          <Skeleton className="h-4 flex-1" />
          <Skeleton className="h-4 w-20" />
        </div>
      ))}
    </div>
  );
}

export function TabError({ what, onRetry }: { what: string; onRetry: () => void }) {
  return (
    <Alert
      tone="err"
      role="alert"
      title={`We couldn't load your ${what}.`}
      actions={
        <Button variant="secondary" icon={RotateCw} onClick={onRetry}>
          Retry
        </Button>
      }
    >
      <p>Check your connection and try again. Nothing you changed is lost.</p>
    </Alert>
  );
}

type QueryStateProps<T> = {
  query: UseQueryResult<T[]>;
  /** "metrics": used in "Loading metrics…" and "We couldn't load your metrics." */
  what: string;
  children: (items: T[]) => ReactNode;
};

/** Loading, error (with Retry) or the tab's content; the tab handles its own empty state. */
export function QueryState<T>({ query, what, children }: QueryStateProps<T>) {
  if (query.isPending) return <TabSkeleton label={`Loading ${what}…`} />;
  if (query.isError) {
    return (
      <TabError
        what={what}
        onRetry={() => {
          void query.refetch();
        }}
      />
    );
  }
  return <>{children(query.data)}</>;
}

/** Small grey monospace details for the data team (spec 2.4, section 3). */
export function Technical({ children }: { children: ReactNode }) {
  return <span className="font-mono text-xs text-muted">{children}</span>;
}
