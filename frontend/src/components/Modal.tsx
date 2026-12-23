import { useId, useRef, type ReactNode } from "react";
import { useDialogFocus } from "./useDialogFocus";

type ModalProps = {
  title: string;
  children: ReactNode;
  /** Buttons, the main one last (right). */
  actions: ReactNode;
  onClose: () => void;
  /** "alertdialog" for a confirmation the user must answer. */
  role?: "dialog" | "alertdialog";
};

/** A centred dialog over a dimmed page; Esc or the backdrop closes it. */
export function Modal({ title, children, actions, onClose, role = "dialog" }: ModalProps) {
  const ref = useRef<HTMLDivElement>(null);
  const titleId = useId();
  const onKeyDown = useDialogFocus(ref, onClose);
  return (
    <div
      className="fixed inset-0 z-40 flex overflow-y-auto animate-fade bg-ink/45 p-4 backdrop-blur-[2px]"
      onMouseDown={(e) => {
        // A press on the backdrop's scrollbar is for scrolling, not closing.
        const width = e.currentTarget.clientWidth;
        if (width === 0 || e.clientX < width) onClose();
      }}
    >
      <div
        ref={ref}
        role={role}
        aria-modal="true"
        aria-labelledby={titleId}
        onKeyDown={onKeyDown}
        onMouseDown={(e) => {
          e.stopPropagation();
        }}
        className="m-auto w-full max-w-[480px] animate-rise rounded-card border border-border bg-surface p-7 shadow-lift"
      >
        <h2 id={titleId} className="text-2xl font-bold tracking-tight text-text">
          {title}
        </h2>
        <div className="mt-3 flex flex-col gap-2 text-sm text-text-2">{children}</div>
        <div className="mt-6 flex justify-end gap-3">{actions}</div>
      </div>
    </div>
  );
}
