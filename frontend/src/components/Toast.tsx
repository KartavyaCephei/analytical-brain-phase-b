import { CircleCheck } from "lucide-react";
import { useEffect } from "react";
import type { ToastState } from "./useToast";

/** How long a toast stays (spec 5.5: auto-hides after 4 s). */
const TOAST_MS = 4000;

type ToastProps = { toast: ToastState; onHide: () => void };

/** Bottom-centre confirmation, read out politely by screen readers. */
export function Toast({ toast, onHide }: ToastProps) {
  useEffect(() => {
    if (toast === null) return;
    const timer = window.setTimeout(onHide, TOAST_MS);
    return () => {
      window.clearTimeout(timer);
    };
  }, [toast, onHide]);

  return (
    <div
      role="status"
      aria-live="polite"
      className="pointer-events-none fixed inset-x-0 bottom-20 z-30 flex justify-center px-4"
    >
      {toast !== null && (
        <p
          key={toast.id}
          className="inline-flex animate-rise items-center gap-2 rounded-full bg-ink px-5 py-2.5 text-sm font-medium text-ink-text shadow-lift"
        >
          <CircleCheck aria-hidden="true" className="size-4 text-ok-border" strokeWidth={1.75} />
          {toast.message}
        </p>
      )}
    </div>
  );
}
