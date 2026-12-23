import type { LucideIcon } from "lucide-react";
import type { ReactNode } from "react";

type EmptyStateProps = {
  icon: LucideIcon;
  /** One sentence. */
  message: string;
  /** One action, usually a button. */
  action?: ReactNode;
};

/** Spec 5.5: icon, one sentence, one action. */
export function EmptyState({ icon: Icon, message, action }: EmptyStateProps) {
  return (
    <div className="flex animate-rise flex-col items-center gap-4 px-6 py-14 text-center">
      <span className="relative inline-flex size-16 items-end justify-center">
        <span aria-hidden="true" className="absolute bottom-0 left-0 h-12 w-8 origin-bottom-left animate-arc rounded-tr-full bg-sand" />
        <span aria-hidden="true" className="absolute right-0 bottom-0 h-9 w-8 origin-bottom-right animate-arc rounded-tl-full bg-slate/70 delay-1" />
        <span className="relative mb-3 inline-flex size-9 items-center justify-center rounded-full bg-surface text-text-2 shadow-card">
          <Icon aria-hidden="true" className="size-4" strokeWidth={1.75} />
        </span>
      </span>
      <p className="max-w-sm text-sm text-text-2">{message}</p>
      {action}
    </div>
  );
}
