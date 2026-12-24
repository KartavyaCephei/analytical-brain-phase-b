/** Made-up visuals for the chart kinds of step 18. Every text is written by hand, as the server would send it. */
import type { Schemas } from "../api/client";

type Visual = Schemas["VisualSpec"];
type Data = Schemas["VisualData"];
type Value = string | number | null;
/** A cell as the server sends it: the raw value and its text. */
type Cell = [value: Value, text: string];

function data(columns: [id: string, label: string][], rows: Cell[][], more: Partial<Data> = {}): Data {
  return {
    columns: columns.map(([id]) => id),
    column_labels: Object.fromEntries(columns),
    rows: rows.map((r) => r.map((c) => c[0])),
    text: rows.map((r) => r.map((c) => c[1])),
    truncated: false,
    ...more,
  };
}

function visual(kind: Visual["kind"], title: string, d: Data, more: Partial<Visual> = {}): Visual {
  return { kind, title, subtitle: "", measure: "m.value", run_ids: ["r1"], priority: 1, data: d, ...more };
}

const ticks = (...list: [number, string][]) => list.map(([value, text]) => ({ value, text }));

const north: Cell = ["North", "North"];
const south: Cell = ["South", "South"];
const east: Cell = ["East", "East"];
const west: Cell = ["West", "West"];
const jan: Cell = ["2026-01-01", "Jan 2026"];
const feb: Cell = ["2026-02-01", "Feb 2026"];
const mar: Cell = ["2026-03-01", "Mar 2026"];
const online: Cell = ["Online", "Online"];
const store: Cell = ["Store", "Store"];

const region: [string, string] = ["d.region", "Region"];
const month: [string, string] = ["d.month", "Month"];
const channel: [string, string] = ["d.channel", "Channel"];
const amount: [string, string] = ["m.value", "Amount"];

export const treemap = visual(
  "treemap",
  "Amount by region",
  data(
    [region, amount],
    [
      [north, [500, "€500"]],
      [south, [300, "€300"]],
      [east, [150, "€150"]],
      [west, [50, "€50"]],
    ],
    { share_text: ["50%", "30%", "15%", "5%"] },
  ),
);

/** Long form: two splits and one value. South has no row for February; East in March is a small group. */
export const heatmapLong = visual(
  "heatmap",
  "Orders by region and month",
  data(
    [region, month, ["m.value", "Orders"]],
    [
      [north, jan, [120, "120"]],
      [north, feb, [90, "90"]],
      [north, mar, [60, "60"]],
      [south, jan, [40, "40"]],
      [south, mar, [80, "80"]],
      [east, jan, [30, "30"]],
      [east, feb, [0, "0"]],
      [east, mar, [null, "fewer than 5"]],
    ],
  ),
);

/** Wide form: one split and one column for each series. */
export const heatmapWide = visual(
  "heatmap",
  "Orders by region and channel",
  data(
    [region, ["m.online", "Online"], ["m.store", "Store"]],
    [
      [north, [120, "120"], [45, "45"]],
      [south, [40, "40"], [null, "fewer than 5"]],
      [east, [null, "Unknown"], [70, "70"]],
    ],
  ),
  { measure: "m.online", series: ["m.online", "m.store"] },
);

export const scatter = visual(
  "scatter",
  "Orders and amount by region",
  data(
    [region, ["m.orders", "Orders"], ["m.value", "Amount"]],
    [
      [north, [120, "120"], [500, "€500"]],
      [south, [80, "80"], [300, "€300"]],
      [east, [30, "30"], [150, "€150"]],
      [west, [10, "10"], [null, "Unknown"]],
    ],
  ),
  {
    series: ["m.orders", "m.value"],
    axis_ticks: { x: ticks([0, "0"], [50, "50"], [100, "100"], [150, "150"]), y: ticks([0, "€0"], [250, "€250"], [500, "€500"]) },
  },
);

const amountTicks = { value: ticks([0, "€0"], [200, "€200"], [400, "€400"], [600, "€600"]) };

/** Long form. Store has no row for February. */
export const stackedLong = visual(
  "stacked_bar",
  "Amount by month and channel",
  data(
    [month, channel, amount],
    [
      [jan, online, [200, "€200"]],
      [jan, store, [150, "€150"]],
      [feb, online, [260, "€260"]],
      [mar, online, [300, "€300"]],
      [mar, store, [null, "fewer than 5"]],
    ],
    { series_total_text: { "m.value": "€910" } },
  ),
  { axis_ticks: amountTicks },
);

export const stackedWide = visual(
  "stacked_bar",
  "Amount by month, online and store",
  data(
    [month, ["m.online", "Online"], ["m.store", "Store"]],
    [
      [jan, [200, "€200"], [150, "€150"]],
      [feb, [260, "€260"], [null, "Unknown"]],
      [mar, [300, "€300"], [120, "€120"]],
    ],
    { series_total_text: { "m.online": "€760", "m.store": "€270" } },
  ),
  { measure: "m.online", series: ["m.online", "m.store"], axis_ticks: amountTicks },
);

export const chartCases: { id: string; title: string; visual: Visual }[] = [
  { id: "treemap", title: "Treemap", visual: treemap },
  { id: "heatmap-long", title: "Heatmap, long data", visual: heatmapLong },
  { id: "heatmap-wide", title: "Heatmap, wide data", visual: heatmapWide },
  { id: "scatter", title: "Scatter", visual: scatter },
  { id: "stacked-long", title: "Stacked columns, long data", visual: stackedLong },
  { id: "stacked-wide", title: "Stacked columns, wide data", visual: stackedWide },
];
