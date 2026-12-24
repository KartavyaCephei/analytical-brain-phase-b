/** The ECharts options of the new kinds. Raw values give positions and sizes; every shown text is from the server. */
import * as ec from "echarts/core";
import type { Matrix, Points, Tick, Tiles } from "./model";
import { escapeHtml, tooltip, type Option, type Palette } from "./options";

const title = (text: string) => "<b>" + escapeHtml(text) + "</b>";
const line = (name: string, text: string) => escapeHtml(name + ": " + text);
const axisLabel = (c: Palette) => ({ fontSize: 11, color: c.muted, hideOverlap: true });

/** A number axis with the ticks of the server. It never cuts a value or a tick off. */
function valueAxis(ticks: Tick[], c: Palette, fromZero: boolean): Option {
  const at = ticks.map((t) => t.value);
  const zero = fromZero ? [0] : [];
  const customValues = { customValues: at };
  return {
    type: "value",
    scale: !fromZero,
    min: (extent: { min: number }) => Math.min(extent.min, ...at, ...zero),
    max: (extent: { max: number }) => Math.max(extent.max, ...at, ...zero),
    axisLine: { show: false },
    axisTick: { show: false, ...customValues },
    splitLine: { lineStyle: { color: c.border, type: "dashed" }, ...customValues },
    axisLabel: { ...axisLabel(c), ...customValues, formatter: (v: number) => ticks.find((t) => t.value === v)?.text ?? "" },
  };
}

export function treemapOption(tiles: Tiles, c: Palette): Option {
  type Item = { data?: { row?: number } };
  const lines = (item: Item) => {
    const t = tiles[item.data?.row ?? -1];
    return t ? [t.name, t.text, t.share] : [];
  };
  return {
    tooltip: { ...tooltip(c), trigger: "item", formatter: (item: Item) => lines(item).map(escapeHtml).join("<br>") },
    series: [
      {
        type: "treemap",
        roam: false,
        nodeClick: false,
        breadcrumb: { show: false },
        top: 0,
        bottom: 0,
        left: 0,
        right: 0,
        itemStyle: { borderColor: c.surface, borderWidth: 0, gapWidth: 3 },
        label: {
          formatter: (item: Item) => lines(item).join("\n"),
          color: c.text,
          fontSize: 11,
          lineHeight: 15,
          overflow: "truncate",
        },
        data: tiles.map((t, row) => ({
          name: t.name,
          value: t.value,
          row,
          // Light, so that the text can be read on every colour in both styles.
          itemStyle: { color: ec.color.modifyAlpha(c.series[tiles.length > c.series.length ? 0 : row] ?? c.border, 0.35) },
        })),
      },
    ],
  };
}

export function scatterOption(m: Points, c: Palette): Option {
  const name = { color: c.muted, fontSize: 11 };
  return {
    grid: { left: 8, right: 18, top: 32, bottom: 28, containLabel: true },
    xAxis: { ...valueAxis(m.xTicks, c, false), name: m.xName, nameLocation: "middle", nameGap: 28, nameTextStyle: name },
    yAxis: { ...valueAxis(m.yTicks, c, false), name: m.yName, nameTextStyle: { ...name, align: "left" } },
    tooltip: {
      ...tooltip(c),
      trigger: "item",
      formatter: ({ dataIndex }: { dataIndex: number }) => {
        const p = m.points[dataIndex];
        return p ? [title(p.name), line(m.xName, p.xText), line(m.yName, p.yText)].join("<br>") : "";
      },
    },
    series: [{ type: "scatter", symbolSize: 11, data: m.points.map((p) => ({ name: p.name, value: [p.x, p.y] })) }],
  };
}

/** The main chart of Home: stacked columns or areas (`flow`). The parts that are not `marked` (-1: none is) are pale. */
export function splitOption(m: Matrix, c: Palette, { flow, marked }: { flow: boolean; marked: number }): Option {
  const base = stackedOption(m, c);
  const series = (base.series as Option[]).map((s, i) => {
    const opacity = marked < 0 || marked === i ? 1 : 0.2;
    if (!flow) return { ...s, itemStyle: { opacity } };
    return { ...s, type: "line", symbol: m.rows.length > 1 ? "none" : "circle", lineStyle: { width: 1.5, opacity }, areaStyle: { opacity: 0.6 * opacity } };
  });
  return { ...base, ...(flow ? { xAxis: { ...(base.xAxis as Option), boundaryGap: false } } : {}), series };
}

export function stackedOption(m: Matrix, c: Palette): Option {
  return {
    grid: { left: 4, right: 14, top: 14, bottom: 6, containLabel: true },
    xAxis: { type: "category", data: m.rows, axisLine: { show: false }, axisTick: { show: false }, axisLabel: axisLabel(c) },
    yAxis: valueAxis(m.ticks, c, true),
    tooltip: {
      ...tooltip(c),
      trigger: "axis",
      formatter: (points: { dataIndex: number }[]) => {
        const row = points[0]?.dataIndex ?? 0;
        return [title(m.rows[row] ?? ""), ...m.cols.map((name, i) => line(name, m.cells[row]?.[i]?.text ?? "missing"))].join("<br>");
      },
    },
    series: m.cols.map((name, i) => ({
      type: "bar",
      name,
      stack: "all",
      barMaxWidth: 40,
      data: m.cells.map((cells) => cells[i]?.value ?? null),
    })),
  };
}
