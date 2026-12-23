import { Check, CloudOff } from "lucide-react";
import { Spinner } from "../../../components/Spinner";
import type { SaveStatus } from "./useCardActions";

/** The footer's save status (spec 17): "Saving…", "All changes saved" or "Not saved · Retry". */
export function SaveState({ status, onRetry }: { status: SaveStatus; onRetry: () => void }) {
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
