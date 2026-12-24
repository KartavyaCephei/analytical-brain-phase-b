import { createElement, type ComponentType } from "react";
import { features } from "../shell/features";
import { Bars } from "./Bars";
import type { Kind, Visual, VisualData } from "./data";
import { DataTable } from "./DataTable";
import { Donut } from "./Donut";
import { Heatmap } from "./Heatmap";
import { Line } from "./Line";
import { Scatter } from "./Scatter";
import { StackedTime } from "./StackedTime";
import { Treemap } from "./Treemap";

export type ChartComponent = ComponentType<{ visual: Visual; data: VisualData }>;

/** Step 18: while the switch is closed, the new kinds are a table. The switch is read at each render. */
const gated = (Drawn: ChartComponent): ChartComponent =>
  function Gated(props) {
    return createElement(features.charts ? Drawn : DataTable, props);
  };

/** One file for each kind of the server; `name` is the word in the choice of charts. */
export const registry: Record<Exclude<Kind, "kpi_card">, { name: string; Component: ChartComponent }> = {
  line: { name: "Line", Component: Line },
  bar_h: { name: "Bars", Component: Bars },
  bar_grouped: { name: "Grouped bars", Component: Bars },
  bar_diverging: { name: "Bars of change", Component: Bars },
  donut: { name: "Donut", Component: Donut },
  stacked_bar: { name: "Stacked columns", Component: gated(StackedTime) },
  treemap: { name: "Treemap", Component: gated(Treemap) },
  heatmap: { name: "Heatmap", Component: gated(Heatmap) },
  scatter: { name: "Scatter", Component: gated(Scatter) },
};
