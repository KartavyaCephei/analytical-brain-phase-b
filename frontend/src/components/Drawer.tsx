import { X } from "lucide-react";
import { useId, useRef, type ReactNode } from "react";
import { useDialogFocus } from "./useDialogFocus";

type DrawerProps = {
  title: string;
  /** A short line under the title (e.g. the item the drawer is about). */
  subtitle?: string;
  children: ReactNode;
  onClose: () => void;
};

/** Spec 4: opens from the right (480px; full screen on phones) and closes with Esc. */
export function Drawer({ title, subtitle, children, onClose }: DrawerProps) {
  const ref = useRef<HTMLDivElement>(null);
  const titleId = useId();
  const onKeyDown = useDialogFocus(ref, onClose);
  return (
    <div className="fixed inset-0 z-40 flex animate-fade justify-end bg-ink/25" onMouseDown={onClose}>
      <div
        ref={ref}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        onKeyDown={onKeyDown}
        onMouseDown={(e) => {
          e.stopPropagation();
        }}
        className="flex h-full w-full animate-slide-in flex-col border-l border-border bg-surface shadow-lift md:w-[480px]"
      >
        <div className="flex items-start justify-between gap-4 border-b border-border px-6 py-4">
          <div className="min-w-0">
            <h2 id={titleId} className="text-xl font-bold tracking-tight text-text">
              {title}
            </h2>
            {subtitle !== undefined && <p className="mt-0.5 truncate text-sm text-muted">{subtitle}</p>}
          </div>
          <button
            type="button"
            data-autofocus
            onClick={onClose}
            aria-label="Close"
            className="rounded-card p-1.5 text-muted transition-colors duration-150 hover:bg-hover hover:text-text"
          >
            <X aria-hidden="true" className="size-5" strokeWidth={1.75} />
          </button>
        </div>
        <div className="flex-1 overflow-y-auto px-6 py-5">{children}</div>
      </div>
    </div>
  );
}
