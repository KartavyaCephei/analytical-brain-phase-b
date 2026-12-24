import { useCallback, useMemo } from "react";
import { Chart } from "./Chart";
import { cellText, rawNumber, seriesOf, type Visual, type VisualData } from "./data";
import { escapeHtml, tooltip, type Option, type Palette } from "./options";

/** A trend. The earlier of two periods is dashed (ASK-108). Every text on it comes from the server. */
export function Line({ visual, data, small = false }: { visual: Visual; data: VisualData; small?: boolean }) {
  const series = useMemo(() => seriesOf(visual, data), [visual, data]);
  const given = visual.axis_ticks?.value;
  const option = useCallback(
    (c: Palette): Option => {
      const ticks = given ?? [];
      const at = ticks.map((t) => t.value);
      const positions = ticks.length ? { customValues: at } : {};
      const label = { fontSize: 11, color: c.muted, hideOverlap: true };
      return {
        grid: small
          ? { top: 4, bottom: 4, left: 1, right: 1 }
          : { left: 4, right: 14, top: 14, bottom: 6, containLabel: true },
        xAxis: {
          type: "category",
          show: !small,
          boundaryGap: false,
          axisLine: { show: false },
          axisTick: { show: false },
          axisLabel: label,
          data: data.rows.map((_, i) => cellText(data, i, 0)),
        },
        yAxis: {
          type: "value",
          show: !small,
          scale: true,
          ...(at.length ? { min: Math.min(...at), max: Math.max(...at) } : {}),
          axisLine: { show: false },
          axisTick: { show: false, ...positions },
          splitLine: { lineStyle: { color: c.border, type: "dashed" }, ...positions },
          axisLabel: {
            ...label,
            ...positions,
            show: ticks.length > 0,
            formatter: (v: number) => ticks.find((t) => t.value === v)?.text ?? "",
          },
        },
        tooltip: small
          ? { show: false }
          : {
              ...tooltip(c),
              trigger: "axis",
              formatter: (points: { dataIndex: number }[]) => {
                const row = points[0]?.dataIndex ?? 0;
                return [
                  "<b>" + escapeHtml(cellText(data, row, 0)) + "</b>",
                  ...series.map((s) => escapeHtml(s.name + ": " + cellText(data, row, s.column))),
                ].join("<br>");
              },
            },
        series: series.map((s, i) => {
          const own = s.earlier ? c.muted : c.series[i % c.series.length];
          return {
            type: "line",
            name: s.name,
            data: data.rows.map((_, row) => rawNumber(data, row, s.column)),
            smooth: 0.3,
            symbol: data.rows.length > 1 ? "none" : "circle",
            itemStyle: { color: own },
            lineStyle: { type: s.earlier ? "dashed" : "solid", width: s.earlier ? 1.4 : 2.5 },
            ...(series.length === 1 ? { areaStyle: { color: own, opacity: 0.1 } } : {}),
          };
        }),
      };
    },
    [data, given, series, small],
  );
  return (
    <>
      <Chart label={visual.title} height={small ? 57 : 255} option={option} />
      {!small && series.length > 1 && <Legend items={series.map((s) => ({ name: s.name, dashed: s.earlier }))} />}
    </>
  );
}

/** Names of the series with their colour. The dashed line is also said in words. */
export function Legend({ items }: { items: { name: string; dashed?: boolean; text?: string }[] }) {
  return (
    <ul className="wrap mt-2 gap-x-5 text-xs">
      {items.map((item, i) => (
        <li key={i} className="row">
          <span
            aria-hidden="true"
            className={item.dashed ? "w-4 border-t-2 border-dashed border-muted" : "size-2 rounded-full"}
            style={item.dashed ? undefined : { background: `var(--color-series-${String((i % 6) + 1)})` }}
          />
          {item.name}
          {item.dashed && <span className="text-muted">(dashed)</span>}
          {item.text !== undefined && <b className="font-semibold">{item.text}</b>}
        </li>
      ))}
    </ul>
  );
}
