import { CircleAlert, CircleCheck, Info, TriangleAlert, type LucideIcon } from "lucide-react";
import type { ReactNode } from "react";

type Tone = "ok" | "info" | "warn" | "err";

const TONES: Record<Tone, { box: string; icon: string; Icon: LucideIcon }> = {
  ok: { box: "border-ok-border bg-ok-bg", icon: "text-ok", Icon: CircleCheck },
  info: { box: "border-info-border bg-info-bg", icon: "text-info", Icon: Info },
  warn: { box: "border-warn-border bg-warn-bg", icon: "text-warn", Icon: TriangleAlert },
  err: { box: "border-err-border bg-err-bg", icon: "text-err", Icon: CircleAlert },
};

type AlertProps = {
  tone: Tone;
  title: string;
  children?: ReactNode;
  actions?: ReactNode;
  /** "alert" for problems the user must act on; "status" for progress or success. */
  role?: "alert" | "status";
};

export function Alert({ tone, title, children, actions, role }: AlertProps) {
  const { box, icon, Icon } = TONES[tone];
  return (
    <div role={role} className={`flex gap-3 rounded-card border p-4 ${box}`}>
      <Icon aria-hidden="true" className={`mt-0.5 size-5 shrink-0 ${icon}`} strokeWidth={1.75} />
      <div className="flex min-w-0 flex-1 flex-col gap-2">
        <p className="text-sm font-semibold text-text">{title}</p>
        {children !== undefined && <div className="flex flex-col gap-2 text-sm text-text-2">{children}</div>}
        {actions !== undefined && <div className="mt-1 flex flex-wrap gap-2">{actions}</div>}
      </div>
    </div>
  );
}
