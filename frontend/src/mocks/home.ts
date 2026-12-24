/** Made-up blocks of Home (step 17). The four regions add up to the main number in every block. */
import type { BlockResult } from "../features/questions/boards/BlockBody";
import { euro, kpi, num, rowsData, table, trend, visual, type Row } from "./make";

export const block = (view_id: string, title: string, more: Partial<BlockResult> = {}): BlockResult => ({
  view_id,
  title,
  subtitle: "",
  status: "ok",
  ...more,
});

const months = (values: number[]): Row[] => ["Aug", "Sep", "Oct", "Nov"].map((m, i) => [m, values[i] ?? null]);
export const salesByMonth = months([362000, 381000, 395000, 412000]);
export const regions: Row[] = [
  ["North", 143000],
  ["South", 112000],
  ["East", 89000],
  ["West", 68000],
];
export const salesTrend = trend("Net sales", salesByMonth, [350000, 400000, 450000]);
export const regionBars = visual("bar_h", "Net sales by region", rowsData(["Region", "Net sales"], regions), {
  dimension: "d.name",
});

/** One line for each channel; the weeks add up to the main number. */
const channels = {
  columns: ["d.week", "online", "store"],
  column_labels: { "d.week": "Week", online: "Online", store: "Store" },
  rows: [
    ["Week 1", 40000, 58000],
    ["Week 2", 42000, 60000],
    ["Week 3", 45000, 60000],
    ["Week 4", 45000, 62000],
  ],
  text: [
    ["Week 1", "€40,000", "€58,000"],
    ["Week 2", "€42,000", "€60,000"],
    ["Week 3", "€45,000", "€60,000"],
    ["Week 4", "€45,000", "€62,000"],
  ],
  series_total_text: { online: "€172,000", store: "€240,000" },
};

export const mainBlock = block("std:sales:main", "Net sales", {
  kpi: kpi("Net sales", "€412,000", 412000),
  change: { text: "+4.3% from October", tone: "better" },
  period_text: "November 2026 by channel",
  chart: visual("line", "Net sales by channel", channels, {
    series: ["online", "store"],
    axis_ticks: { value: [30000, 50000, 70000].map((value) => ({ value, text: euro(value) })) },
  }),
});

const card = (id: string, title: string, values: number[], text: string, change: string, tone: "better" | "worse", format = num) =>
  block(id, title, {
    kpi: kpi(title, text, values.at(-1) ?? null),
    change: { text: change, tone },
    trend: trend(title, months(values), [], format),
  });
export const kpiBlocks = [
  card("std:sales:orders", "Orders", [3050, 3120, 3180, 3240], "3,240", "+1.9%", "better"),
  card("std:sales:margin", "Gross margin", [118000, 121000, 119000, 116000], "€116,000", "−2.5%", "worse", euro),
  card("std:sales:units", "Units", [8100, 8350, 8420, 8610], "8,610", "+2.3%", "better"),
];

export const focusBlock = block("std:sales:focus", "In focus", {
  period_text: "November against October",
  items: [
    {
      kind: "fall",
      title: "East fell by €6,000",
      text: "The biggest fall over the regions.",
      tone: "worse",
      question: "Net sales in East by month",
    },
    {
      kind: "rise",
      title: "North rose by €15,000",
      text: "The biggest rise over the regions.",
      tone: "better",
      question: "Net sales in North by month",
    },
  ],
});

export const rankingBlock = block("std:sales:ranking", "Regions by net sales", {
  table: table("Regions by net sales", rowsData(["Region", "Net sales"], regions), { grand_total_text: { "m.value": "€412,000" } }),
});

export const detailBlock = block("std:sales:ranking_detail", "North", {
  kpi: kpi("Net sales", "€143,000", 143000),
  change: { text: "+11.7%", tone: "better" },
  trend: trend("North", months([119000, 124000, 128000, 143000]), []),
  share: { text: "34.7%", value: 0.347 },
  others: [
    { label: "Orders", value: { text: "1,120" }, change: { text: "+3.0%", tone: "better" } },
    { label: "Gross margin", value: { text: "€41,000" }, change: { text: "−1.0%", tone: "worse" } },
  ],
});
