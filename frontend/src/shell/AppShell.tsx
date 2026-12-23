import { ChevronDown, Layers, LockKeyhole, Pause, Play } from "lucide-react";
import { useRef, useState } from "react";
import { Outlet, useLocation } from "react-router";
import { MotionPaused } from "../components/motion";
import { useStatus } from "../api/onboarding";
import { useSession } from "../state/session";
import { Stepper } from "./Stepper";
import { UserMenu } from "./UserMenu";
import { currentStepIndex, STEPS } from "./steps";

function Progress({ current, connected }: { current: number; connected: boolean }) {
  const [open, setOpen] = useState(false);
  const toggle = useRef<HTMLButtonElement>(null);
  return (
    <div onBlur={(event) => {
      if (!event.currentTarget.contains(event.relatedTarget)) setOpen(false);
    }} onKeyDown={(event) => {
      if (event.key === "Escape") {
        setOpen(false);
        toggle.current?.focus();
      }
    }}>
      <button ref={toggle} type="button" aria-controls="progress-menu" aria-expanded={open}
        aria-label={`Onboarding progress, Step ${String(current + 1)} of ${String(STEPS.length)}`}
        onClick={() => { setOpen(!open); }}
        className="flex h-10 items-center gap-2 rounded-lg px-2 text-xs whitespace-nowrap hover:bg-hover">
        Step {current + 1} of {STEPS.length}
        <ChevronDown aria-hidden="true" className={open ? "size-4 rotate-180" : "size-4"} />
      </button>
      <div id="progress-menu" className={`absolute top-full left-2 max-h-[calc(100dvh-4rem)] w-76 max-w-[95vw] overflow-auto rounded-b-xl border border-border bg-surface p-4 shadow-xl md:left-10 ${open ? "animate-rise" : "hidden"}`}>
        <Stepper current={current} />
        <p className="mt-4 flex items-center gap-2 border-t border-border px-4 pt-4 text-xs text-muted">
          <LockKeyhole aria-hidden="true" className="size-4" />
          <span>{connected ? "Connected" : "Not connected yet"}</span> · <span>Read-only database</span>
        </p>
      </div>
    </div>
  );
}

const NOT_CONNECTED = new Set(["company", "connection"]);

export function AppShell() {
  const { data: status } = useStatus();
  const companyName = useSession((s) => s.companyName);
  const current = status === undefined ? 0 : currentStepIndex(status.stage);
  const connected = status !== undefined && !NOT_CONNECTED.has(status.stage);

  const [paused, setPaused] = useState(false);
  const location = useLocation();
  return (
    <div data-paused={paused} className="flex min-h-dvh flex-col">
      <header className="sticky top-0 z-30 flex h-14 items-center gap-2 border-b border-border bg-surface px-4 md:gap-5 md:px-10">
        <p className="flex min-w-0 items-center gap-2 text-sm font-semibold tracking-tight">
          <Layers className="size-6 shrink-0 text-brand" aria-hidden="true" />
          <span className="truncate">{companyName ?? "Onboarding"}</span>
        </p>
        <Progress key={location.key} current={current} connected={connected} />
        <div className="ml-auto flex shrink-0 items-center gap-1 md:gap-4">
          <button type="button" className="grid size-9 place-items-center rounded-full text-brand hover:bg-brand-soft motion-reduce:hidden"
            title={paused ? "Resume illustrations" : "Pause illustrations"}
            aria-label={paused ? "Resume illustrations" : "Pause illustrations"}
            onClick={() => { setPaused(!paused); }}>
            {paused ? <Play aria-hidden="true" className="size-4" /> : <Pause aria-hidden="true" className="size-4" />}
          </button>
          <UserMenu />
        </div>
      </header>
      <main className="flex min-w-0 flex-1 flex-col"><MotionPaused.Provider value={paused}><Outlet /></MotionPaused.Provider></main>
    </div>
  );
}
