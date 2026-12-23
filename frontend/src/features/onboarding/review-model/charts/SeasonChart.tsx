import { BarChart } from "echarts/charts";
import { GridComponent } from "echarts/components";
import * as echarts from "echarts/core";
import { SVGRenderer } from "echarts/renderers";
import ReactEChartsCore from "echarts-for-react/lib/core";
import type { Schemas } from "../../../../api/client";
import { MONTHS } from "../rcaFormat";
import { ACCENT, AXIS_TEXT, SERIES_FADED } from "./chartTheme";

echarts.use([BarChart, GridComponent, SVGRenderer]);

/** Month of year: peak months tall and highlighted, low months short (shape only, no values). */
export function SeasonChart({ season }: { season: Schemas["Season"] }) {
  const peak = new Set(season.peak_months);
  const low = new Set(season.low_months);
  const data = MONTHS.map((_, i) => {
    const month = i + 1;
    const value = peak.has(month) ? 3 : low.has(month) ? 1 : 2;
    return { value, itemStyle: { color: peak.has(month) ? ACCENT : SERIES_FADED } };
  });
  return (
    <div aria-hidden="true" className="h-24 w-full max-w-sm">
      <ReactEChartsCore
        echarts={echarts}
        opts={{ renderer: "svg" }}
        style={{ height: "100%", width: "100%" }}
        option={{
          animation: false,
          grid: { left: 4, right: 4, top: 4, bottom: 20 },
          xAxis: {
            type: "category",
            data: [...MONTHS],
            axisTick: { show: false },
            axisLabel: { fontSize: 10, color: AXIS_TEXT },
          },
          yAxis: { type: "value", show: false, max: 3 },
          series: [{ type: "bar", barMaxWidth: 14, data }],
        }}
      />
    </div>
  );
}
