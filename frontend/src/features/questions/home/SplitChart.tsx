/** The main chart of Home by its split part (HOM-3). The form and the highlight are of the browser only. */
import { useCallback, useMemo, useState } from "react";
import { Drawn } from "../boards/BlockBody";
import { splitOption } from "../charts/builders";
import { Chart } from "../charts/Chart";
import { cellText, type Visual, type VisualData } from "../charts/data";
import { Values } from "../charts/DataTable";
import { stackedModel } from "../charts/model";
import type { Palette } from "../charts/options";
import { Seg } from "../shell/controls";

/** The total of a part: the server gives it by the name of the part. */
function totalOf(data: VisualData, dimension: string | null | undefined, name: string): string | undefined {
  const totals = data.series_total_text;
  const column = data.columns.indexOf(dimension ?? "");
  const row = data.rows.findIndex((_, r) => column >= 0 && cellText(data, r, column) === name);
  return totals?.[name] ?? totals?.[String(data.rows[row]?.[column])];
}

export function SplitChart({ chart }: { chart: Visual }) {
  const [form, setForm] = useState(0);
  const [marked, mark] = useState<string | null>(null);
  const { data } = chart;
  const model = useMemo(() => (chart.kind === "stacked_bar" && data ? stackedModel(chart, data) : null), [chart, data]);
  const option = useCallback(
    (c: Palette) => (model ? splitOption(model, c, { flow: form === 0, marked: marked === null ? -1 : model.cols.indexOf(marked) }) : {}),
    [model, form, marked],
  );
  // One line (a number that cannot be split), or data without texts: the table.
  if (!model || !data) return <Drawn visual={chart} />;
  return (
    <>
      <Seg label="Chart type" options={["Flow", "Columns"]} value={form} set={setForm} />
      <Chart label={chart.title} option={option} />
      <ul className="mt-3 grid grid-cols-2 gap-2 sm:grid-cols-4" aria-label="Highlight">
        {model.cols.map((name, i) => {
          const total = totalOf(data, chart.dimension, name);
          return (
            <li key={name} className="min-w-0 border-l-2" style={{ borderColor: `var(--color-series-${String((i % 6) + 1)})` }}>
              <button
                type="button"
                aria-pressed={marked === name}
                className={"w-full rounded-r-lg px-3 py-1 text-left hover:bg-subtle " + (marked === name ? "bg-brand-soft" : "")}
                onClick={() => {
                  mark(marked === name ? null : name);
                }}
              >
                <span className="sub block wrap-anywhere">{name}</span>
                {total !== undefined && <b className="block font-semibold">{total}</b>}
              </button>
            </li>
          );
        })}
      </ul>
      <Values visual={chart} data={data} />
    </>
  );
}
