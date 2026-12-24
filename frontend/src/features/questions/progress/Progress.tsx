/** Step 13. A phase is shown only when its line has arrived; no timer moves it (PRG-8). */
import { Activity, Check, CircleAlert } from "lucide-react";
import type { Schemas } from "../../../api/client";
import { DataTable } from "../charts/DataTable";
import { registry } from "../charts/registry";

export type ProgressLine = Schemas[
  | "AcceptedLine"
  | "InterpretedLine"
  | "RecordsLine"
  | "ChartLine"
  | "CheckingLine"
  | "CheckedLine"
  | "DoneLine"
  | "ErrorLine"];

const PHASES = ["Reading your question", "Matching records", "Comparing periods", "Checking totals"];
const PHASE: Partial<Record<NonNullable<ProgressLine["type"]>, number>> = {
  accepted: 0,
  interpreted: 0,
  records: 1,
  chart: 2,
  checking: 3,
  checked: 3,
};

function PhaseChart({ visual }: { visual: Schemas["VisualSpec"] }) {
  if (!visual.data) return null;
  const Drawn = visual.kind === "kpi_card" ? DataTable : registry[visual.kind].Component;
  return <Drawn visual={visual} data={visual.data} />;
}

export function Progress({ lines }: { lines?: ProgressLine[] }) {
  const step = Math.max(-1, ...(lines ?? []).map((l) => (l.type ? (PHASE[l.type] ?? -1) : -1)));
  if (!lines || step < 0)
    return (
      <section role="status" className="box row text-muted">
        <Activity size={16} aria-hidden="true" className="animate-pulse" />
        Preparing your answer…
      </section>
    );
  const chips = [...new Set(lines.flatMap((l) => (l.type === "interpreted" ? l.chips : [])))];
  const records = lines.findLast((l) => l.type === "records");
  const chart = lines.findLast((l) => l.type === "chart");
  const checked = lines.findLast((l) => l.type === "checked" || l.type === "checking");
  return (
    <section role="status" className="box min-w-0">
      <div className="split">
        <strong>{PHASES[step]}</strong>
        <span className="sub">{step + 1} / 4</span>
      </div>
      <div aria-hidden="true" className="my-4 grid grid-cols-4 gap-1">
        {PHASES.map((name, i) => (
          <div key={name} className={"h-1 rounded " + (i <= step ? "bg-brand" : "bg-subtle")} />
        ))}
      </div>
      <div className="min-h-[190px] min-w-0">
        {step === 0 && (
          <div className="wrap">
            {chips.map((chip) => (
              <span key={chip} className="animate-rise rounded-md bg-subtle px-3 py-2 wrap-anywhere">
                {chip}
              </span>
            ))}
          </div>
        )}
        {step === 1 &&
          records?.type === "records" &&
          records.rows.map((r) => (
            <div key={r.label} className="split rule animate-rise py-2">
              {r.label}
              <b>{r.value_text}</b>
            </div>
          ))}
        {step === 2 && chart?.type === "chart" && <PhaseChart visual={chart.visual} />}
        {step === 3 &&
          (checked?.type === "checked" ? (
            <div className="row">
              {checked.passed ? <Check size={17} aria-hidden="true" /> : <CircleAlert size={17} aria-hidden="true" />}
              {checked.text}
            </div>
          ) : (
            <p className="sub">Checking…</p>
          ))}
      </div>
    </section>
  );
}
