import { BuilderMotion } from "../../../../components/DataMotion";
import { X } from "lucide-react";
import { useId, useRef, useState, type ReactNode } from "react";
import { Button } from "../../../../components/Button";
import { Modal } from "../../../../components/Modal";
import { useDialogFocus } from "../../../../components/useDialogFocus";

type BuilderPanelProps = {
  title: string;
  subtitle?: string;
  /** Unsaved changes: closing asks "Discard changes?" first (spec section 17). */
  dirty: boolean;
  signal?: number;
  metric?: boolean;
  onClose: () => void;
  /** The buttons, bottom right: Cancel, then the main one. */
  footer: (requestClose: () => void) => ReactNode;
  /** Tailwind width of the panel on larger screens. */
  widthClass: string;
  children: ReactNode;
};

/**
 * The large side panel the rule and metric builders open in: from the right, full screen
 * on small screens, Esc or the backdrop closes it, and unsaved changes are never lost
 * without asking.
 */
export function BuilderPanel({ title, subtitle, signal = 0, metric = false, dirty, onClose, footer, widthClass, children }: BuilderPanelProps) {
  const ref = useRef<HTMLDivElement>(null);
  const titleId = useId();
  const [asking, setAsking] = useState(false);
  const requestClose = () => {
    if (dirty) setAsking(true);
    else onClose();
  };
  const onKeyDown = useDialogFocus(ref, requestClose);

  return (
    <>
      <div className="fixed inset-0 z-40 flex justify-end bg-text/20" onMouseDown={requestClose}>
        <div
          ref={ref}
          role="dialog"
          aria-modal="true"
          aria-labelledby={titleId}
          onKeyDown={onKeyDown}
          onMouseDown={(e) => {
            e.stopPropagation();
          }}
          className={`flex h-full w-full motion-safe:animate-slide-in flex-col border-l border-border bg-surface shadow-xl ${widthClass}`}
        >
          <div className="flex items-center gap-4 border-b border-border bg-page px-6 py-4">
            <BuilderMotion metric={metric} signal={signal} />
            <div className="min-w-0 flex-1">
              <h2 id={titleId} className="text-2xl font-bold tracking-tight text-text">
                {title}
              </h2>
              {subtitle !== undefined && <p className="mt-0.5 text-sm text-muted">{subtitle}</p>}
            </div>
            <button
              type="button"
              data-autofocus
              onClick={requestClose}
              aria-label="Close"
              className="rounded-card p-1.5 text-muted transition-colors duration-150 hover:bg-hover hover:text-text"
            >
              <X aria-hidden="true" className="size-5" strokeWidth={1.75} />
            </button>
          </div>
          <div className="min-h-0 flex-1 overflow-y-auto">{children}</div>
          <div className="flex justify-end gap-3 border-t border-border bg-surface px-6 py-4">{footer(requestClose)}</div>
        </div>
      </div>
      {asking && (
        <Modal
          role="alertdialog"
          title="Discard changes?"
          onClose={() => {
            setAsking(false);
          }}
          actions={
            <>
              <Button
                variant="secondary"
                onClick={() => {
                  setAsking(false);
                }}
              >
                Keep editing
              </Button>
              <Button onClick={onClose}>Discard changes</Button>
            </>
          }
        >
          <p>Your changes have not been saved. If you close now, they will be lost.</p>
        </Modal>
      )}
    </>
  );
}
