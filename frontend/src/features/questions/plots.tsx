import { useEffect, useRef } from "react";
import * as ec from "echarts/core";
import {
  TreemapChart,
  HeatmapChart,
  FunnelChart,
  ScatterChart,
  BarChart,
  LineChart,
  PieChart,
} from "echarts/charts";
import {
  GridComponent,
  TitleComponent,
  TooltipComponent,
  VisualMapComponent,
} from "echarts/components";
import { SVGRenderer } from "echarts/renderers";
ec.use([
  TreemapChart,
  HeatmapChart,
  FunnelChart,
  ScatterChart,
  BarChart,
  LineChart,
  PieChart,
  GridComponent,
  TitleComponent,
  TooltipComponent,
  VisualMapComponent,
  SVGRenderer,
]);
import {
  type ChartType,
  sum,
  metrics,
  colors,
  required,
  display,
  money,
  projection,
  type Report,
} from "./model";
import { splitSeries, channels, bridge, drivers } from "./model";
const ink = "#182f3b",
  font = "Inter Variable,sans-serif";
const axis = {
  axisLine: { show: false },
  axisTick: { show: false },
  axisLabel: { fontSize: 11, color: "#737678", hideOverlap: true },
};
const grid = { left: 4, right: 8, top: 14, bottom: 6, containLabel: true };
const yaxis = {
  ...axis,
  type: "value",
  splitNumber: 4,
  splitLine: { lineStyle: { color: "#e9eaea", type: "dashed" } },
};
const base = {
  animationDuration: 360,
  animationEasing: "cubicOut" as const,
  textStyle: { fontFamily: font },
  color: colors,
  tooltip: {
    trigger: "axis",
    confine: true,
    backgroundColor: "#fff",
    borderColor: "#e6e7e7",
    textStyle: { fontSize: 12 },
    valueFormatter: (v: number) =>
      v.toLocaleString("en-IN", { maximumFractionDigits: 2 }),
  },
};
type Option = Record<string, unknown>;
export function Chart({
  o,
  h = 242,
  label = "Interactive chart",
}: {
  o: Option;
  h?: number;
  label?: string;
}) {
  const ref = useRef<HTMLDivElement>(null),
    instance = useRef<ec.ECharts | null>(null);
  const previous = useRef("");
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const c = ec.init(el, undefined, { renderer: "svg" });
    instance.current = c;
    const observer = new ResizeObserver(() => {
      c.resize();
    });
    observer.observe(el);
    return () => {
      previous.current = "";
      observer.disconnect();
      c.dispose();
    };
  }, []);
  useEffect(() => {
    const key = JSON.stringify(o);
    if (previous.current === key) return;
    previous.current = key;
    instance.current?.setOption(
      {
        ...base,
        ...o,
        animation: !matchMedia("(prefers-reduced-motion: reduce)").matches,
      },
      true,
    );
  }, [o]);
  return (
    <div
      role="img"
      aria-label={label}
      ref={ref}
      className="min-w-0 w-full"
      style={{ height: h }}
    />
  );
}
type Props = { r: Report; k?: number; h?: number };
export function Flow({
  r,
  h = 268,
  bars = false,
  active = -1,
}: { bars?: boolean; active?: number } & Props) {
  return (
    <Chart
      h={h}
      label="Daily revenue by channel"
      o={{
        grid,
        xAxis: { ...axis, type: "category", boundaryGap: bars, data: r.labels },
        yAxis: { ...yaxis, axisLabel: { ...axis.axisLabel, formatter: money } },
        tooltip: { ...base.tooltip, valueFormatter: money },
        series: splitSeries(r.series).map((data, i) => ({
          name: required(channels[i]),
          type: bars ? "bar" : "line",
          stack: "sales",
          data,
          smooth: 0.36,
          symbol: "none",
          barMaxWidth: 38,
          areaStyle: { opacity: active < 0 || active === i ? 0.9 : 0.14 },
          itemStyle: {
            color: required(colors[i]),
            opacity: active < 0 || active === i ? 1 : 0.2,
          },
          lineStyle: { color: "white", width: 1.5 },
          animationDelay: bars ? (j: number) => j * 17 + i * 50 : i * 110,
        })),
      }}
    />
  );
}
export function Line({
  r,
  k = 0,
  h = 200,
  small = false,
}: { small?: boolean } & Props) {
  const val = (v: number) => display(v, k);
  return (
    <Chart
      label="Period comparison"
      h={h}
      o={{
        grid: small ? { top: 4, bottom: 4, left: 1, right: 1 } : grid,
        xAxis: {
          ...axis,
          type: "category",
          show: !small,
          boundaryGap: false,
          data: r.labels,
        },
        yAxis: {
          ...yaxis,
          scale: true,
          show: !small,
          axisLabel: { ...axis.axisLabel, formatter: val },
        },
        tooltip: small
          ? { show: false }
          : { ...base.tooltip, valueFormatter: val },
        series: [required(r.prev[k]), required(r.lines[k])].map((data, i) => ({
          type: "line",
          name: i ? "Current" : "Previous",
          symbol: "none",
          smooth: 0.34,
          data,
          itemStyle: { color: i ? required(colors[k]) : "#b9bdbc" },
          lineStyle: { type: i ? "solid" : "dashed", width: i ? 2.5 : 1.4 },
          areaStyle: i
            ? {
                color: new ec.graphic.LinearGradient(0, 0, 0, 1, [
                  { offset: 0, color: required(colors[k]) + "49" },
                  { offset: 1, color: required(colors[k]) + "00" },
                ]),
              }
            : undefined,
        })),
      }}
    />
  );
}
export function Drivers({ r, k = 0, h = 205 }: Props) {
  const v = required(r.values[k]),
    delta = v - v / (1 + required(r.growth[k]) / 100);
  const fmt = (n: number) => (n < 0 ? "−" : "+") + display(Math.abs(n), k);
  return (
    <Chart
      label="Signed driver impact"
      h={h}
      o={{
        grid: { ...grid, left: 4, right: 6 },
        tooltip: { ...base.tooltip, valueFormatter: fmt },
        xAxis: { ...yaxis, axisLabel: { show: false } },
        yAxis: {
          ...axis,
          type: "category",
          data: drivers,
          inverse: true,
          axisLabel: { color: ink, fontSize: 12 },
        },
        series: [
          {
            type: "bar",
            barWidth: 19,
            data: bridge(delta).map((value) => ({
              value,
              itemStyle: {
                borderRadius: 4,
                color: value < 0 ? required(colors[3]) : required(colors[0]),
              },
            })),
            animationDelay: (i: number) => i * 140,
          },
        ],
      }}
    />
  );
}
export function Fan({
  r,
  k = 0,
  h = 260,
  adjust = 0,
  columns = false,
}: Props & { adjust?: number; columns?: boolean }) {
  const { base: b, next } = projection(r, k, adjust);
  if (columns)
    return (
      <Chart
        label="Forecast scenarios by period"
        h={h}
        o={{
          grid,
          xAxis: {
            ...axis,
            type: "category",
            data: ["Days 1–30", "Days 31–60", "Days 61–90"],
          },
          yAxis: {
            ...yaxis,
            axisLabel: {
              ...axis.axisLabel,
              formatter: (n: number) => display(n, k),
            },
          },
          tooltip: {
            ...base.tooltip,
            valueFormatter: (n: number) => display(n, k),
          },
          series: [0.9, 1, 1.1].map((factor, i) => ({
            type: "bar",
            name: ["Low", "Expected", "High"][i],
            barMaxWidth: 34,
            data: next.map((n) => factor * n),
            itemStyle: { color: ["#c6daea", "#184d75", "#6ca6c4"][i] },
          })),
        }}
      />
    );
  const history = [0.81, 0.93, 0.86, 0.98, 0.94, 1].map((v) => v * b);
  const vals = [...Array<null>(5).fill(null), b, ...next];
  const val = (v: number) => display(v, k);
  return (
    <Chart
      label="90-day scenario projection with demand range"
      h={h}
      o={{
        grid,
        xAxis: {
          ...axis,
          type: "category",
          boundaryGap: false,
          data: [
            "−5 mo",
            "−4",
            "−3",
            "−2",
            "−1",
            "Now",
            "+30d",
            "+60d",
            "+90d",
          ],
        },
        yAxis: {
          ...yaxis,
          scale: true,
          axisLabel: { ...axis.axisLabel, formatter: val },
        },
        tooltip: { ...base.tooltip, valueFormatter: val },
        series: [
          ...[0.9, 0.2].map((factor, i) => ({
            type: "line",
            stack: "range",
            symbol: "none",
            silent: true,
            tooltip: { show: false },
            areaStyle: i ? { color: "#93c7e2", opacity: 0.45 } : undefined,
            lineStyle: { opacity: 0 },
            data: vals.map((n, j) =>
              n === null ? null : j === 5 ? (i ? 0 : b) : n * factor,
            ),
            animationDelay: 480,
          })),
          {
            name: "Historical baseline",
            type: "line",
            data: history,
            smooth: 0.25,
            symbol: "none",
            itemStyle: { color: ink },
            animationDuration: 500,
          },
          {
            name: "Projected",
            type: "line",
            data: vals,
            lineStyle: { type: "dashed", width: 3 },
            itemStyle: { color: required(colors[0]) },
            symbolSize: 8,
            animationDelay: 520,
          },
        ],
      }}
    />
  );
}

export function AnswerPlot({ r, k = 0, kind }: { kind: ChartType } & Props) {
  const values = required(r.lines[k]);
  const label = required(metrics[k]);
  const format = (v: number) => display(v, k);
  const tip = { ...base.tooltip, trigger: "item", valueFormatter: format };
  const palette = [
    "#184d75",
    "#4685ac",
    "#79b8ce",
    "#a9cadd",
    "#6e91ad",
    "#587492",
  ];
  const channelData = splitSeries(values);
  const byChannel = channelData.map((v, i) => ({
    name: required(channels[i]),
    value: sum(v),
  }));
  const channelMetric = k === 3 ? "Daily order value" : label;
  function plot(title: string, description: string, o: Option) {
    return (
      <>
        <Chart label={title} h={255} o={{ color: palette, ...o }} />
        <p className="sub mt-2">{description}</p>
      </>
    );
  }
  switch (kind) {
    case "Driver bars":
      return <Drivers r={r} k={k} h={255} />;
    case "Line":
      return (
        <>
          <Line r={r} k={k} h={255} />
          <p className="sub">
            Solid line · current period &nbsp; / &nbsp; Dashed line · previous
            period
          </p>
        </>
      );
    case "Stacked columns":
      return plot(
        "Daily channel totals",
        channelMetric + " by day · " + channels.join(" / "),
        {
          grid,
          xAxis: { ...axis, type: "category", data: r.labels },
          yAxis: {
            ...yaxis,
            axisLabel: { ...axis.axisLabel, formatter: format },
          },
          tooltip: { ...base.tooltip, valueFormatter: format },
          series: channelData.map((data, i) => ({
            type: "bar",
            name: channels[i],
            stack: "channel",
            data,
            barMaxWidth: 35,
          })),
        },
      );
    case "Donut":
      return plot(
        "Channel mix",
        byChannel
          .map(
            (d) =>
              d.name + " " + ((100 * d.value) / sum(values)).toFixed(1) + "%",
          )
          .join(" · "),
        {
          tooltip: tip,
          series: [
            {
              type: "pie",
              radius: ["42%", "70%"],
              avoidLabelOverlap: true,
              itemStyle: { borderWidth: 3, borderColor: "#fff" },
              data: byChannel,
              label: { formatter: "{b}", fontSize: 11 },
              labelLine: { length: 8, length2: 5 },
            },
          ],
          media: [
            {
              query: { maxWidth: 390 },
              option: {
                series: [
                  {
                    type: "pie",
                    label: { show: false },
                    labelLine: { show: false },
                  },
                ],
              },
            },
          ],
        },
      );
    case "Treemap": {
      const country = r.region === "All India";
      const data = country
        ? r.states.map((v) => ({
            name: v.name,
            value: required(
              [
                v.value,
                v.orders,
                (v.value * v.margin) / 100,
                (v.value * 100000) / Math.max(1, v.orders),
              ][k],
            ),
          }))
        : byChannel;
      return plot(
        "Treemap",
        label +
          (country ? " by market" : " by channel") +
          " · Larger rectangles show higher values.",
        {
          tooltip: tip,
          series: [
            {
              type: "treemap",
              top: 0,
              left: 0,
              data,
              roam: false,
              nodeClick: false,
              breadcrumb: { show: false },
              width: "100%",
              height: "100%",
              label: {
                show: true,
                formatter: ({ name, value }: { name: string; value: number }) =>
                  name + "\n" + format(value),
                lineHeight: 18,
              },
              itemStyle: { borderWidth: 2, borderColor: "#fff", gapWidth: 2 },
            },
          ],
        },
      );
    }
    case "Heatmap": {
      const cells = channelData.flatMap((row, i) =>
        row.map((n, j) => [j, i, n]),
      );
      return plot(
        "Daily channel heatmap",
        channelMetric +
          " by day and channel · Darker cells indicate higher values.",
        {
          grid: { ...grid, top: 4 },
          xAxis: { ...axis, type: "category", data: r.labels },
          yAxis: { ...axis, type: "category", data: channels },
          visualMap: {
            show: false,
            min: 0,
            max: Math.max(...channelData.flat()),
            dimension: 2,
            inRange: { color: ["#ecf5fc", "#8dbddb", "#174a72"] },
          },
          tooltip: {
            trigger: "item",
            confine: true,
            formatter: ({
              value: [j, i, n],
            }: {
              value: [number, number, number];
            }) =>
              required(r.labels[j]) +
              " · " +
              required(channels[i]) +
              " · " +
              format(n),
          },
          series: [
            {
              type: "heatmap",
              data: cells,
              itemStyle: { borderWidth: 1, borderColor: "#fff" },
            },
          ],
        },
      );
    }
    case "Scatter": {
      const metric = k === 1 ? 0 : k;
      const data = required(r.lines[1]).map((n, i) => [
        Math.round(n),
        required(required(r.lines[metric])[i]),
        required(r.labels[i]),
      ]);
      return plot(
        "Orders versus " + required(metrics[metric]),
        "Each point is one day · Orders on the horizontal axis, " +
          required(metrics[metric]).toLowerCase() +
          " on the vertical axis.",
        {
          grid,
          xAxis: { ...yaxis, scale: true },
          yAxis: {
            ...yaxis,
            scale: true,
            axisLabel: {
              ...axis.axisLabel,
              formatter: (v: number) => display(v, metric),
            },
          },
          tooltip: {
            trigger: "item",
            confine: true,
            formatter: ({
              value: [orders, n, d],
            }: {
              value: [number, number, string];
            }) =>
              d + " · " + String(orders) + " orders · " + display(n, metric),
          },
          series: [{ type: "scatter", symbolSize: 11, data }],
        },
      );
    }
    case "Funnel": {
      const orders = required(r.values[1]);
      return plot(
        "Order conversion",
        "Illustrative funnel · Visits and checkout counts are estimated from sample orders.",
        {
          tooltip: { trigger: "item", confine: true },
          series: [
            {
              type: "funnel",
              left: "6%",
              width: "88%",
              top: 6,
              bottom: 6,
              minSize: "45%",
              gap: 4,
              label: {
                position: "inside",
                formatter: "{b}  {c}",
                fontWeight: 600,
                color: "white",
              },
              data: ["Visits", "Cart additions", "Checkouts", "Orders"].map(
                (name, i) => ({
                  name,
                  value: Math.round(orders * required([8, 3, 1.5, 1][i])),
                  itemStyle: {
                    color: required(
                      ["#527f9d", "#396e95", "#245a80", "#153e60"][i],
                    ),
                  },
                }),
              ),
            },
          ],
        },
      );
    }
    case "Waterfall": {
      const end = required(r.values[k]),
        start = end / (1 + required(r.growth[k]) / 100);
      const steps = bridge(end - start);
      const offsets = steps.map(
        (n, i) => start + sum(steps.slice(0, i)) + Math.min(0, n),
      );
      return plot(
        "Waterfall of change",
        "Estimated contributions from previous to current " +
          label.toLowerCase() +
          " · Blue adds, terracotta subtracts.",
        {
          grid,
          xAxis: {
            ...axis,
            type: "category",
            data: ["Prior", ...drivers, "Now"],
            axisLabel: { ...axis.axisLabel, interval: 0, rotate: 32 },
          },
          yAxis: {
            ...yaxis,
            min: Math.min(...offsets, start, end) * 0.97,
            axisLabel: { ...axis.axisLabel, formatter: format },
          },
          tooltip: {
            ...tip,
            formatter: ({
              dataIndex: i,
              name,
            }: {
              dataIndex: number;
              name: string;
            }) =>
              name +
              " · " +
              (i === 0
                ? format(start)
                : i === 5
                  ? format(end)
                  : (required(steps[i - 1]) < 0 ? "−" : "+") +
                    format(Math.abs(required(steps[i - 1])))),
          },
          series: [
            {
              type: "bar",
              silent: true,
              stack: "delta",
              data: [0, ...offsets, 0],
              itemStyle: { color: "transparent" },
              emphasis: { disabled: true },
            },
            {
              type: "bar",
              stack: "delta",
              data: [
                start,
                ...steps.map((n) => ({
                  value: Math.abs(n),
                  itemStyle: { color: n < 0 ? colors[3] : colors[1] },
                })),
                end,
              ],
            },
          ],
        },
      );
    }
  }
}
