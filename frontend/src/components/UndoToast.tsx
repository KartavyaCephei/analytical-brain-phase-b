import { CircleCheck, Undo2 } from "lucide-react";
import { useEffect } from "react";

/** Undo toasts stay a little longer than plain ones, so there is time to press Undo. */
const UNDO_TOAST_MS = 8000;

export type UndoToastState = { id: number; message: string; onUndo: () => void } | null;

type UndoToastProps = { toast: UndoToastState; onHide: () => void };

/** Bottom-centre confirmation with an Undo button ("Confirmed 4 items · Undo"). */
export function UndoToast({ toast, onHide }: UndoToastProps) {
  useEffect(() => {
    if (toast === null) return;
    const timer = window.setTimeout(onHide, UNDO_TOAST_MS);
    return () => {
      window.clearTimeout(timer);
    };
  }, [toast, onHide]);

  return (
    <div aria-live="polite" className="pointer-events-none fixed inset-x-0 bottom-20 z-30 flex justify-center px-4">
      {toast !== null && (
        <div
          key={toast.id}
          data-toast
          className="pointer-events-auto inline-flex items-center gap-3 rounded-card bg-text py-1.5 pr-1.5 pl-3.5 text-sm font-medium text-white shadow-lg"
        >
          <CircleCheck aria-hidden="true" className="size-4 text-ok-border" strokeWidth={1.75} />
          <span>{toast.message}</span>
          <button
            type="button"
            onClick={() => {
              toast.onUndo();
              onHide();
            }}
            className="inline-flex items-center gap-1.5 rounded-card px-2.5 py-1 font-medium text-white underline-offset-2 hover:bg-white/10"
          >
            <Undo2 aria-hidden="true" className="size-3.5" strokeWidth={2} />
            Undo
          </button>
        </div>
      )}
    </div>
  );
}
