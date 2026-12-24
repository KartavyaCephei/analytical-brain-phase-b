import { useState, type ReactNode } from "react";
import { Select } from "../shell/controls";
import { DataTable } from "./DataTable";
import { cellText, type Kind, type Visual, type VisualData } from "./data";
import { registry } from "./registry";

/** The names of the periods that are not complete, as the server writes them in the rows. */
function openPeriods(visual: Visual, data: VisualData): string[] {
  return data.rows.flatMap((r, i) =>
    typeof r[0] === "string" && visual.partial_buckets?.some((b) => b.slice(0, 10) === String(r[0]).slice(0, 10))
      ? [cellText(data, i, 0)]
      : [],
  );
}

/** One chart with its title and, when the server offers other correct kinds, the choice between them. `action` gets the kind that was chosen. */
export function ChartCard({ visual, action }: { visual: Visual; action?: ReactNode | ((chosen?: Kind) => ReactNode) }) {
  const [choice, choose] = useState(0);
  const views = [visual, ...(visual.alternatives ?? [])].filter((v) => v.data && v.kind !== "kpi_card");
  const shown = views[choice];
  if (!shown?.data) return null;
  const entry = shown.kind === "kpi_card" ? undefined : registry[shown.kind];
  const Drawn = entry?.Component ?? DataTable;
  const open = openPeriods(shown, shown.data);
  const kinds = views.map((v) => (v.kind === "kpi_card" ? "" : registry[v.kind].name));
  // Two views of one kind get different names, so that each can be chosen.
  const names = kinds.map((name, i) => {
    const before = kinds.slice(0, i).filter((x) => x === name).length;
    return before ? name + " " + String(before + 1) : name;
  });
  return (
    <section aria-label={shown.title} className="my-5 min-w-0 rounded-2xl border border-border bg-surface p-4 sm:p-5">
      <div className="split mb-4">
        <div className="min-w-0">
          <h3>{shown.title}</h3>
          {shown.subtitle && <p className="sub">{shown.subtitle}</p>}
        </div>
        <div className="row noprint">
          {names.length > 1 && (
            <Select label="Chart type" options={names} value={names[choice] ?? ""} set={(name) => { choose(names.indexOf(name)); }} />
          )}
          {typeof action === "function" ? action(choice > 0 ? shown.kind : undefined) : action}
        </div>
      </div>
      <Drawn visual={shown} data={shown.data} />
      {shown.data.truncated && <p className="sub mt-2">Only the first {shown.data.rows.length} rows are shown.</p>}
      {shown.note && <p className="sub mt-2">{shown.note}</p>}
      {open.length > 0 && <p className="sub mt-2">Not a complete period: {open.join(", ")}</p>}
    </section>
  );
}
