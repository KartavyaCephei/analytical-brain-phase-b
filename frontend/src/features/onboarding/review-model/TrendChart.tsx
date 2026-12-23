import { LineChart } from "echarts/charts";
import { GridComponent, TooltipComponent } from "echarts/components";
import * as echarts from "echarts/core";
import { SVGRenderer } from "echarts/renderers";
import ReactEChartsCore from "echarts-for-react/lib/core";
import type { Schemas } from "../../../api/client";
import { AXIS_TEXT, GRID_LINE, SERIES_COLOUR } from "./charts/chartTheme";
import { formatPeriod, formatValue } from "./format";

echarts.use([LineChart, GridComponent, TooltipComponent, SVGRenderer]);



function summary(points: readonly { label: string; value: number }[], unit: string | null): string | null {
  const first = points[0];
  const last = points[points.length - 1];
  if (first === undefined || last === undefined || points.length < 2) return null;
  const from = formatValue(String(first.value), unit);
  const to = formatValue(String(last.value), unit);
  return `${from} in ${first.label}, ${to} in ${last.label}.`;
}

/** A small trend for a metric's detail panel, with a text summary (spec section 19). */
export function TrendChart({ trend, unit }: { trend: readonly Schemas["PeriodValue"][]; unit: string | null }) {
  const points = trend
    .filter((p): p is { period: string; value: string } => p.value !== null && Number.isFinite(Number(p.value)))
    .map((p) => ({ label: formatPeriod(p.period), value: Number(p.value) }));
  if (points.length === 0) return null;
  return (
    <figure className="flex flex-col gap-2">
      <figcaption className="text-xs font-medium text-muted">
        By month{unit !== null && unit !== "" ? ` (${unit})` : ""}
      </figcaption>
      <div aria-hidden="true" className="h-36 w-full">
        <ReactEChartsCore
          echarts={echarts}
          opts={{ renderer: "svg" }}
          style={{ height: "100%", width: "100%" }}
          option={{
            animation: false,
            grid: { left: 8, right: 8, top: 8, bottom: 4, containLabel: true },
            tooltip: { trigger: "axis" },
            xAxis: { type: "category", data: points.map((p) => p.label), axisLabel: { fontSize: 10, color: AXIS_TEXT } },
            yAxis: {
              type: "value",
              scale: true,
              axisLabel: { fontSize: 10, color: AXIS_TEXT },
              splitLine: { lineStyle: { color: GRID_LINE } },
            },
            series: [{ type: "line", data: points.map((p) => p.value), itemStyle: { color: SERIES_COLOUR }, symbolSize: 5 }],
          }}
        />
      </div>
      <p className="text-sm text-text-2">{summary(points, unit)}</p>
    </figure>
  );
}
