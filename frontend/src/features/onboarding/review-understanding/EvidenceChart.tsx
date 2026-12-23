import { BarChart } from "echarts/charts";
import { GridComponent, TooltipComponent } from "echarts/components";
import * as echarts from "echarts/core";
import { SVGRenderer } from "echarts/renderers";
import ReactEChartsCore from "echarts-for-react/lib/core";
import { AXIS_TEXT, GRID_LINE, SERIES_COLOUR } from "../review-model/charts/chartTheme";
import type { ChartSpec } from "./cards";

echarts.use([BarChart, GridComponent, TooltipComponent, SVGRenderer]);



/** A small evidence chart (spec 5.4) with its text summary for screen readers (spec 19). */
export function EvidenceChart({ chart }: { chart: ChartSpec }) {
  return (
    <figure className="flex flex-col gap-2">
      {chart.title !== null && (
        <figcaption className="text-xs font-medium text-muted">
          {chart.title}
          {chart.unit !== null && ` (${chart.unit})`}
        </figcaption>
      )}
      {chart.labels.length > 0 && (
        <div aria-hidden="true" className="h-40 w-full">
          <ReactEChartsCore
            echarts={echarts}
            opts={{ renderer: "svg" }}
            style={{ height: "100%", width: "100%" }}
            option={{
              animation: false,
              grid: { left: 8, right: 8, top: 8, bottom: 4, containLabel: true },
              tooltip: { trigger: "axis" },
              xAxis: { type: "category", data: chart.labels, axisLabel: { fontSize: 10, color: AXIS_TEXT } },
              yAxis: { type: "value", axisLabel: { fontSize: 10, color: AXIS_TEXT }, splitLine: { lineStyle: { color: GRID_LINE } } },
              series: [{ type: "bar", data: chart.values, itemStyle: { color: SERIES_COLOUR, borderRadius: [3, 3, 0, 0] }, barMaxWidth: 28 }],
            }}
          />
        </div>
      )}
      {chart.summary !== null && <p className="text-sm text-text-2">{chart.summary}</p>}
    </figure>
  );
}
