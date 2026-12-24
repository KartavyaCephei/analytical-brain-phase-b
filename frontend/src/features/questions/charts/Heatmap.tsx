import type { CSSProperties } from "react";
import type { Visual, VisualData } from "./data";
import { DataTable } from "./DataTable";
import { heatmapModel } from "./model";

/** A real table. The colour strength comes from the raw value; a cell without a value has no colour. */
export function Heatmap({ visual, data }: { visual: Visual; data: VisualData }) {
  const m = heatmapModel(visual, data);
  if (!m) return <DataTable visual={visual} data={data} />;
  const values = m.cells.flat().flatMap((c) => (typeof c?.value === "number" ? [c.value] : []));
  const low = Math.min(...values);
  const span = Math.max(...values) - low;
  // At most 40 %: the text stays readable in both styles.
  const strength = (value: number) => String(span ? 6 + (34 * (value - low)) / span : 23) + "%";
  return (
    <div className="min-w-0 overflow-x-auto" role="region" aria-label={visual.title} tabIndex={0}>
      <table className="w-full border-separate border-spacing-0.5 text-xs">
        <caption className="sr-only">
          {visual.title}. Rows: {m.rowHead}
          {m.colHead && ", columns: " + m.colHead}
        </caption>
        <thead>
          <tr>
            <th scope="col" className="sticky left-0 bg-surface pr-2 text-left font-semibold">
              {m.rowHead}
            </th>
            {m.cols.map((name, i) => (
              <th key={i} scope="col" className="px-2 py-1 font-semibold text-muted">
                {name}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {m.rows.map((name, r) => (
            <tr key={r}>
              <th scope="row" className="sticky left-0 bg-surface pr-2 text-left font-normal">
                {name}
              </th>
              {m.cells[r]?.map((cell, i) => {
                const value = cell?.value ?? null;
                return (
                  <td
                    key={i}
                    className={
                      "h-9 min-w-14 rounded px-2 text-center whitespace-nowrap " +
                      (value === null ? "" : "bg-[color-mix(in_srgb,var(--color-brand)_var(--heat),var(--color-surface))]")
                    }
                    style={value === null ? undefined : ({ "--heat": strength(value) } as CSSProperties)}
                  >
                    {cell?.text}
                  </td>
                );
              })}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
