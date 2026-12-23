import { BarChart } from "echarts/charts";
import { GridComponent, MarkLineComponent, TooltipComponent } from "echarts/components";
import * as echarts from "echarts/core";
import { SVGRenderer } from "echarts/renderers";
import ReactEChartsCore from "echarts-for-react/lib/core";
import { useId } from "react";
import type { Schemas } from "../../../../api/client";
import { AXIS_TEXT, GRID_LINE, MARKER, SERIES_COLOUR, SERIES_FADED } from "./chartTheme";
import { questionChartData } from "./questionChartData";

echarts.use([BarChart, GridComponent, MarkLineComponent, TooltipComponent, SVGRenderer]);

// The evidence chart behind a rule question (spec 5.2: "small histogram … with markers"):
// the distribution from the card's evidence.chart, with the options' cut-offs marked and the
// chosen option's bars highlighted. The Questions tab (B4.4) renders it inside each question
// card; keep the props stable.
export interface QuestionChartProps {
  card: Schemas["ReviewCard"];
  /** The option the user has picked (or the suggested one), to highlight it. */
  selectedOptionId?: string | null;
}

export function QuestionChart({ card, selectedOptionId }: QuestionChartProps) {
  const captionId = useId();
  const data = questionChartData(card, selectedOptionId);
  if (data === null) return null;
  const { chart, marks, selected, selectedLabel } = data;
  const highlight = selected.length > 0;
  const caption = chart.title === null ? null : `${chart.title}${chart.unit === null ? "" : ` (${chart.unit})`}`;

  return (
    <figure className="flex flex-col gap-2" aria-labelledby={caption === null ? undefined : captionId}>
      {caption !== null && (
        <figcaption id={captionId} className="text-xs font-medium text-muted">
          {caption}
        </figcaption>
      )}
      {chart.labels.length > 0 && (
        <div aria-hidden="true" className="h-40 w-full max-w-xl">
          <ReactEChartsCore
            echarts={echarts}
            opts={{ renderer: "svg" }}
            style={{ height: "100%", width: "100%" }}
            option={{
              animation: false,
              grid: { left: 8, right: 8, top: 16, bottom: 4, containLabel: true },
              tooltip: { trigger: "axis" },
              xAxis: {
                type: "category",
                data: chart.labels,
                axisLabel: { fontSize: 10, color: AXIS_TEXT, interval: 0, hideOverlap: true },
              },
              yAxis: {
                type: "value",
                axisLabel: { fontSize: 10, color: AXIS_TEXT },
                splitLine: { lineStyle: { color: GRID_LINE } },
              },
              series: [
                {
                  type: "bar",
                  barMaxWidth: 28,
                  data: chart.values.map((value, i) => ({
                    value,
                    itemStyle: {
                      color: !highlight || selected.includes(i) ? SERIES_COLOUR : SERIES_FADED,
                      borderRadius: [3, 3, 0, 0],
                    },
                  })),
                  ...(marks.length > 0 && {
                    markLine: {
                      silent: true,
                      symbol: "none",
                      label: { show: false },
                      lineStyle: { color: MARKER, type: "dashed", width: 1 },
                      data: marks.map((label) => ({ xAxis: label })),
                    },
                  }),
                },
              ],
            }}
          />
        </div>
      )}
      {(chart.summary !== null || selectedLabel !== null) && (
        <p className="text-sm text-text-2">
          {chart.summary}
          {selectedLabel !== null && `${chart.summary === null ? "" : " "}Highlighted: ${selectedLabel}.`}
        </p>
      )}
    </figure>
  );
}
