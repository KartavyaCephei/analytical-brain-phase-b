import {
  Activity,
  Building2,
  Calculator,
  Check,
  Database,
  Rocket,
  ScanSearch,
  Table2,
  Workflow,
  type LucideIcon,
} from "lucide-react";
import { Link, useLocation } from "react-router";
import { STEP_GROUPS, STEPS, type Step } from "./steps";

type StepState = "done" | "current" | "todo";

const ICONS: Record<string, LucideIcon> = {
  company: Building2,
  connect: Database,
  choose: Table2,
  understand: ScanSearch,
  logic: Workflow,
  numbers: Calculator,
  ready: Rocket,
};

function StepRow({ step, state }: { step: Step; state: StepState }) {
  const Icon = ICONS[step.key] ?? Check;
  const tone =
    state === "current"
      ? "bg-brand-soft text-text shadow-[inset_0_0_0_1px_var(--color-border)]"
      : state === "done"
        ? "text-text/85 hover:bg-brand-soft/60 hover:text-text"
        : "text-muted";
  const content = (
    <>
      <Icon aria-hidden="true" className="size-[18px] shrink-0" strokeWidth={1.75} />
      <span className="flex-1">{step.label}</span>
      {state === "done" && (
        <span className="inline-flex size-4 items-center justify-center rounded-full bg-brand text-surface">
          <Check aria-hidden="true" className="size-2.5" strokeWidth={3} />
        </span>
      )}
      {state === "current" && <span aria-hidden="true" className="size-1.5 rounded-full bg-brand" />}
      {state === "done" && <span className="sr-only">, done</span>}
      {state === "todo" && <span className="sr-only">, not started</span>}
    </>
  );
  const box = `flex items-center gap-3 rounded-full px-4 py-2.5 text-sm transition-colors duration-200 ${tone}`;

  if (state === "done" && step.route !== null) {
    return (
      <Link to={step.route} className={box}>
        {content}
      </Link>
    );
  }
  return (
    <div className={box} aria-current={state === "current" ? "step" : undefined}>
      {content}
    </div>
  );
}

/** Sidebar navigation: done steps can be opened, the current one is marked, future ones are not clickable. */
export function Stepper({ current }: { current: number }) {
  const previewAnalysis = import.meta.env.MODE === "mocks" && current < 3;
  const viewingAnalysis = useLocation().pathname === "/onboarding/working";
  return (
    <nav aria-label="Onboarding steps" className="flex flex-col gap-5">
      {STEP_GROUPS.map((group) => (
        <div key={group.label} className="flex flex-col gap-1">
          <p className="mb-1 px-4 text-[11px] font-semibold tracking-[0.14em] text-muted uppercase">
            {group.label}
          </p>
          {group.label === "Understand" && (
            <Link reloadDocument={previewAnalysis} to={previewAnalysis ? "/onboarding/working?stage=understanding&demo=agents" : "/onboarding/working?view=analysis"} aria-current={viewingAnalysis ? "step" : undefined}
              className="flex items-center gap-3 rounded-full px-4 py-2.5 text-sm hover:bg-brand-soft aria-current:bg-brand-soft">
              <Activity size={18} aria-hidden="true"/>Data analysis
            </Link>
          )}
          {group.steps.map((step) => {
            const index = STEPS.indexOf(step);
            const state: StepState = index < current ? "done" : index === current && !viewingAnalysis ? "current" : "todo";
            return <StepRow key={step.key} step={step} state={state} />;
          })}
        </div>
      ))}
    </nav>
  );
}
