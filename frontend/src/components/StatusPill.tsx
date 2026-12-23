import { Check, CircleAlert, Clock, Sparkles, X, type LucideIcon } from "lucide-react";

export type PillStatus = "confirmed" | "needs_you" | "auto_approved" | "rejected" | "skipped";

const PILLS: Record<PillStatus, { label: string; tone: string; Icon: LucideIcon }> = {
  confirmed: { label: "Confirmed", tone: "border-ok-border bg-ok-bg text-ok", Icon: Check },
  needs_you: { label: "Needs you", tone: "border-warn-border bg-warn-bg text-warn", Icon: CircleAlert },
  auto_approved: { label: "Auto-approved", tone: "border-info-border bg-info-bg text-info", Icon: Sparkles },
  rejected: { label: "Not right", tone: "border-err-border bg-err-bg text-err", Icon: X },
  skipped: { label: "Answer later", tone: "border-border bg-hover text-text-2", Icon: Clock },
};

/** Spec 5.5 status pill: colour plus an icon and a word, never colour alone. */
export function StatusPill({ status, label }: { status: PillStatus; label?: string }) {
  const { label: text, tone, Icon } = PILLS[status];
  return (
    <span className={`inline-flex shrink-0 items-center gap-1 rounded-full border px-2 py-0.5 text-xs font-medium ${tone}`}>
      <Icon aria-hidden="true" className="size-3" strokeWidth={2} />
      {label ?? text}
    </span>
  );
}
