import { useCallback, useMemo } from "react";
import { scatterOption } from "./builders";
import { Chart } from "./Chart";
import type { Visual, VisualData } from "./data";
import { DataTable, Values } from "./DataTable";
import { scatterModel } from "./model";
import type { Palette } from "./options";

/** Two values of each name as one point. */
export function Scatter({ visual, data }: { visual: Visual; data: VisualData }) {
  const model = useMemo(() => scatterModel(visual, data), [visual, data]);
  const option = useCallback((c: Palette) => (model ? scatterOption(model, c) : {}), [model]);
  if (!model) return <DataTable visual={visual} data={data} />;
  return (
    <>
      <Chart label={visual.title} height={300} option={option} />
      <Values visual={visual} data={data} />
    </>
  );
}
