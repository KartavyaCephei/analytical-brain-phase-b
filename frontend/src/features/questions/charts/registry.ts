import type { ComponentType } from "react";
import { Bars } from "./Bars";
import type { Kind, Visual, VisualData } from "./data";
import { Donut } from "./Donut";
import { Heatmap } from "./Heatmap";
import { Line } from "./Line";
import { Scatter } from "./Scatter";
import { StackedTime } from "./StackedTime";
import { Treemap } from "./Treemap";

export type ChartComponent = ComponentType<{ visual: Visual; data: VisualData }>;

/** One file for each kind of the server; `name` is the word in the choice of charts. */
export const registry: Record<Exclude<Kind, "kpi_card">, { name: string; Component: ChartComponent }> = {
  line: { name: "Line", Component: Line },
  bar_h: { name: "Bars", Component: Bars },
  bar_grouped: { name: "Grouped bars", Component: Bars },
  bar_diverging: { name: "Bars of change", Component: Bars },
  donut: { name: "Donut", Component: Donut },
  stacked_bar: { name: "Stacked columns", Component: StackedTime },
  treemap: { name: "Treemap", Component: Treemap },
  heatmap: { name: "Heatmap", Component: Heatmap },
  scatter: { name: "Scatter", Component: Scatter },
};
