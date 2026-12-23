import { BarChart } from "echarts/charts";
import { GridComponent, TooltipComponent } from "echarts/components";
import * as echarts from "echarts/core";
import { SVGRenderer } from "echarts/renderers";
import ReactEChartsCore from "echarts-for-react/lib/core";
import { useId } from "react";
import type { Schemas } from "../../../../api/client";
import { AXIS_TEXT, GRID_LINE, SERIES_COLOUR } from "./chartTheme";
import { driverSummary, percent } from "./driverSummary";

echarts.use([BarChart, GridComponent, TooltipComponent, SVGRenderer]);

type Dimension = Schemas["DriverDimension"];

/** What moves a number: a horizontal bar per column, strongest first, with a text summary. */
export function DriverBars({ metricName, dimensions }: { metricName: string; dimensions: readonly Dimension[] }) {
  const captionId = useId();
  if (dimensions.length === 0) return null;
  const sorted = [...dimensions].sort((a, b) => b.share - a.share);
  return (
    <figure className="flex w-full max-w-xl flex-col gap-2" aria-labelledby={captionId}>
      <figcaption id={captionId} className="text-xs font-medium text-muted">
        How much each one moves {metricName}
      </figcaption>
      <div aria-hidden="true" className="w-full" style={{ height: `${String(sorted.length * 28 + 32)}px` }}>
        <ReactEChartsCore
          echarts={echarts}
          opts={{ renderer: "svg" }}
          style={{ height: "100%", width: "100%" }}
          option={{
            animation: false,
            grid: { left: 8, right: 40, top: 4, bottom: 4, containLabel: true },
            tooltip: { trigger: "axis", axisPointer: { type: "shadow" }, valueFormatter: (v: unknown) => `${String(v)}%` },
            xAxis: {
              type: "value",
              max: 100,
              axisLabel: { fontSize: 10, color: AXIS_TEXT, formatter: "{value}%" },
              splitLine: { lineStyle: { color: GRID_LINE } },
            },
            yAxis: {
              type: "category",
              inverse: true,
              data: sorted.map((d) => d.name),
              axisTick: { show: false },
              axisLabel: { fontSize: 11, color: AXIS_TEXT },
            },
            series: [
              {
                type: "bar",
                barMaxWidth: 16,
                data: sorted.map((d) => percent(d.share)),
                itemStyle: { color: SERIES_COLOUR, borderRadius: [0, 3, 3, 0] },
                label: { show: true, position: "right", fontSize: 11, color: AXIS_TEXT, formatter: "{c}%" },
              },
            ],
          }}
        />
      </div>
      <p className="text-sm text-text-2">{driverSummary(metricName, sorted)}</p>
    </figure>
  );
}
