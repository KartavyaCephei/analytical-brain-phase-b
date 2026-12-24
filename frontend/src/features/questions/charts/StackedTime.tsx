import { useCallback, useMemo } from "react";
import { stackedOption } from "./builders";
import { Chart } from "./Chart";
import type { Visual, VisualData } from "./data";
import { DataTable, Values } from "./DataTable";
import { Legend } from "./Line";
import { stackedModel } from "./model";
import type { Palette } from "./options";

/** Columns over time, one part for each series. A total is shown only when the server sends its text. */
export function StackedTime({ visual, data }: { visual: Visual; data: VisualData }) {
  const model = useMemo(() => stackedModel(visual, data), [visual, data]);
  const option = useCallback((c: Palette) => (model ? stackedOption(model, c) : {}), [model]);
  if (!model) return <DataTable visual={visual} data={data} />;
  const total = (column: number | undefined) => data.series_total_text?.[data.columns[column ?? -1] ?? ""];
  // Long data have one value column: its total is the total of all series.
  const all = model.colHead ? total(model.values[0]?.column) : undefined;
  return (
    <>
      <Chart label={visual.title} option={option} />
      <Legend
        items={model.cols.map((name, i) => {
          const text = model.colHead ? undefined : total(model.values[i]?.column);
          return text === undefined ? { name } : { name, text };
        })}
      />
      {all !== undefined && <p className="sub mt-2">Total: {all}</p>}
      <Values visual={visual} data={data} />
    </>
  );
}
