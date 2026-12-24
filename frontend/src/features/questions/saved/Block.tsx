import { useId, type ReactNode } from "react";
import { RotateCcw } from "lucide-react";
import { Alert } from "../../../components/Alert";
import { Skeleton } from "../../../components/Skeleton";

type Props = { title: string; state: "ready" | "loading" | "failed"; retry?: () => void; children?: ReactNode };

/** One block of a page with its own loading and failed state (SAV-8, case 12). The others are not affected. */
export function Block({ title, state, retry, children }: Props) {
  const id = useId();
  return (
    <section className="box min-w-0 space-y-3" aria-labelledby={id}>
      <h3 id={id} className="wrap-anywhere">
        {title}
      </h3>
      {state === "ready" ? (
        children
      ) : state === "loading" ? (
        <div role="status" aria-label={"Loading " + title} className="space-y-2">
          <Skeleton className="h-8 w-2/3" />
          <Skeleton className="h-20 w-full" />
          <p className="sub">Loading…</p>
        </div>
      ) : (
        <Alert
          tone="err"
          role="alert"
          title={title + " could not be loaded"}
          actions={
            retry && (
              <button type="button" className="btn" onClick={retry}>
                <RotateCcw size={13} aria-hidden="true" />
                Try again
              </button>
            )
          }
        >
          <p>The other blocks are not affected.</p>
        </Alert>
      )}
    </section>
  );
}
