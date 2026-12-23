import { LineChart } from "echarts/charts";
import { GridComponent } from "echarts/components";
import * as echarts from "echarts/core";
import { SVGRenderer } from "echarts/renderers";
import ReactEChartsCore from "echarts-for-react/lib/core";
import type { Schemas } from "../../../api/client";
import { SERIES_COLOUR } from "../review-model/charts/chartTheme";

echarts.use([LineChart, GridComponent, SVGRenderer]);

/** A small monthly trend that draws itself in. Decorative: the card carries the text summary. */
export function TrendSparkline({ trend, colour = SERIES_COLOUR }: { trend: readonly Schemas["PeriodValue"][]; colour?: string }) {
  const values = trend.map((p) => (p.value === null ? null : Number(p.value)));
  if (values.filter((v) => v !== null).length < 2) return null;
  return (
    <div aria-hidden="true" className="h-20 w-full">
      <ReactEChartsCore
        echarts={echarts}
        opts={{ renderer: "svg" }}
        style={{ height: "100%", width: "100%" }}
        option={{
          animation: typeof window.matchMedia === "function" && !window.matchMedia("(prefers-reduced-motion: reduce)").matches,
          animationDuration: 850,
          animationEasing: "cubicOut",
          grid: { left: 2, right: 6, top: 8, bottom: 2 },
          xAxis: { type: "category", show: false, boundaryGap: false, data: trend.map((p) => p.period) },
          yAxis: { type: "value", show: false, scale: true },
          series: [
            {
              type: "line",
              data: values,
              smooth: 0.35,
              showSymbol: false,
              endLabel: { show: false },
              lineStyle: { color: colour, width: 2.25 },
              areaStyle: {
                color: {
                  type: "linear",
                  x: 0,
                  y: 0,
                  x2: 0,
                  y2: 1,
                  colorStops: [
                    { offset: 0, color: `${colour}40` },
                    { offset: 1, color: `${colour}00` },
                  ],
                },
              },
            },
          ],
        }}
      />
    </div>
  );
}
