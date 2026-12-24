import { useEffect, useRef } from "react";
import * as ec from "echarts/core";
import { BarChart, LineChart, PieChart, ScatterChart, TreemapChart } from "echarts/charts";
import { GridComponent, TooltipComponent } from "echarts/components";
import { SVGRenderer } from "echarts/renderers";
import { useTheme } from "../../../styles/theme";
import { palette, type Option, type Palette } from "./options";

ec.use([BarChart, LineChart, PieChart, ScatterChart, TreemapChart, GridComponent, TooltipComponent, SVGRenderer]);

type ChartProps = { option: (colours: Palette) => Option; label: string; height?: number };

export function Chart({ option, label, height = 255 }: ChartProps) {
  const theme = useTheme((s) => s.theme);
  const box = useRef<HTMLDivElement>(null);
  const chart = useRef<ec.ECharts | null>(null);
  useEffect(() => {
    if (!box.current) return;
    const made = ec.init(box.current, undefined, { renderer: "svg" });
    chart.current = made;
    const observer = new ResizeObserver(() => {
      made.resize();
    });
    observer.observe(box.current);
    return () => {
      observer.disconnect();
      made.dispose();
    };
  }, []);
  useEffect(() => {
    const colours = palette();
    chart.current?.setOption(
      {
        animationDuration: 360,
        animationEasing: "cubicOut",
        animation: !matchMedia("(prefers-reduced-motion: reduce)").matches,
        textStyle: { fontFamily: "Inter Variable,sans-serif" },
        color: colours.series,
        ...option(colours),
      },
      true,
    );
  }, [option, theme]);
  return <div role="img" aria-label={label} ref={box} className="w-full min-w-0" style={{ height }} />;
}
