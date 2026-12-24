import { useEffect, useId, useRef, type ReactNode } from "react";
import { X } from "lucide-react";

/** A sheet over the page. The browser's own <dialog> keeps the focus inside and closes on Escape. Without `close` it stays open. */
export function Dialog({ title, close, wide = false, children }: { title: string; close?: () => void; wide?: boolean; children: ReactNode }) {
  const ref = useRef<HTMLDialogElement>(null);
  const id = useId();
  useEffect(() => {
    const el = ref.current;
    if (el && !el.open) el.showModal();
  }, []);
  return (
    <dialog
      ref={ref}
      aria-labelledby={id}
      onClose={() => {
        // The browser may close it at a second Escape, also when the first was refused.
        if (close) close();
        else ref.current?.showModal();
      }}
      onCancel={(e) => {
        if (!close) e.preventDefault();
      }}
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) close?.();
      }}
      className={
        "m-auto max-h-[88vh] w-[calc(100%-2rem)] animate-rise overflow-auto rounded-2xl bg-surface p-0 text-text shadow-xl backdrop:bg-overlay " +
        (wide ? "max-w-3xl" : "max-w-md")
      }
    >
      <div className="p-5 sm:p-7">
        <div className="split mb-5">
          <h2 id={id}>{title}</h2>
          {close && (
            <button type="button" className="icon" aria-label="Close" onClick={close}>
              <X size={18} />
            </button>
          )}
        </div>
        {children}
      </div>
    </dialog>
  );
}
