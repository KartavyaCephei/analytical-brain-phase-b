/** Step 13. A phase is shown only when its line has arrived; no timer moves it (PRG-8). */
import { useState } from "react";
import { Activity, ArrowRight, Check, CircleAlert } from "lucide-react";
import type { Schemas, StreamLine } from "../../../api/client";
import { ChartCard } from "../charts/ChartCard";
import { DataTable } from "../charts/DataTable";
import { registry } from "../charts/registry";

const PHASES = ["Reading your question", "Matching records", "Comparing periods", "Checking totals"];
const PHASE: Partial<Record<NonNullable<StreamLine["type"]>, number>> = {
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

export function Progress({ lines }: { lines?: StreamLine[] | undefined }) {
  const [values, showValues] = useState(false);
  const step = Math.max(-1, ...(lines ?? []).map((l) => (l.type ? (PHASE[l.type] ?? -1) : -1)));
  if (!lines || step < 0)
    return (
      <section role="status" className="box row text-muted">
        <Activity size={16} aria-hidden="true" className="animate-pulse" />
        Preparing your answer…
      </section>
    );
  const charts = lines.flatMap((l) => (l.type === "chart" ? [l.visual] : []));
  if (values)
    return (
      <section className="min-w-0 space-y-4" aria-label="Values of the answer">
        <div role="status" className="box row text-muted">
          <Activity size={16} aria-hidden="true" className="animate-pulse" />
          Writing the text
        </div>
        {charts.map((v, i) => (
          <ChartCard key={i} visual={v} />
        ))}
      </section>
    );
  const chips = [...new Set(lines.flatMap((l) => (l.type === "interpreted" ? l.chips : [])))];
  const records = lines.findLast((l) => l.type === "records");
  const chart = charts.at(-1);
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
        {step === 2 && chart && <PhaseChart visual={chart} />}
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
      {charts.length > 0 && (
        <button
          type="button"
          className="link mt-4"
          onClick={() => {
            showValues(true);
          }}
        >
          Show answer <ArrowRight size={14} aria-hidden="true" />
        </button>
      )}
    </section>
  );
}
