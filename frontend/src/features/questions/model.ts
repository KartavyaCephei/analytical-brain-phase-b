export const pages = [
  "home",
  "ask",
  "working",
  "answer",
  "rca",
  "forecast",
  "markets",
  "history",
  "boards",
  "build",
  "dashboard",
  "alerts",
] as const;
export type Page = (typeof pages)[number];
export type Mode = "answer" | "rca" | "forecast";
export const prompts = {
  answer: "How are sales performing across India?",
  rca: "Why did sales decline in Maharashtra?",
  forecast: "What will revenue look like next quarter?",
};
export const modes = {
  answer: "Analysis",
  rca: "Root cause",
  forecast: "Forecast",
};
export const metrics = [
  "Revenue",
  "Orders",
  "Gross profit",
  "Avg. order value",
];
export const names = [
  "Maharashtra",
  "Karnataka",
  "Gujarat",
  "Tamil Nadu",
  "Uttar Pradesh",
  "Delhi",
  "Telangana",
  "Rajasthan",
  "West Bengal",
  "Kerala",
  "Haryana",
  "Andhra Pradesh",
  "Punjab",
  "Madhya Pradesh",
  "Odisha",
  "Bihar",
  "Assam",
  "Goa",
  "Uttarakhand",
  "Chhattisgarh",
  "Jharkhand",
  "Himachal Pradesh",
  "Jammu and Kashmir",
  "Tripura",
  "Chandigarh",
  "Manipur",
  "Meghalaya",
  "Nagaland",
  "Arunachal Pradesh",
  "Sikkim",
  "Mizoram",
  "Ladakh",
  "Puducherry",
  "Andaman and Nicobar Islands",
  "Lakshadweep",
  "Dadra and Nagar Haveli and Daman and Diu",
];
export const products = ["All products", "Lighting", "Cables", "Switches"];
export const shares = [1, 0.46, 0.34, 0.2];
export const day = () =>
  Math.floor((Date.now() - new Date().getTimezoneOffset() * 60000) / 86400000);
export const date = (d: number, year = false) =>
  new Date(d * 86400000).toLocaleDateString("en-GB", {
    timeZone: "UTC",
    day: "numeric",
    month: "short",
    ...(year ? { year: "numeric" } : {}),
  });
export const fmt = (n: number) => Math.round(n).toLocaleString("en-IN");
export const money = (n: number) =>
  "₹" +
  (n >= 100
    ? (n / 100).toFixed(2) + " Cr"
    : n >= 1
      ? n.toFixed(2) + " L"
      : fmt(n * 100000));
export const display = (n: number, i = 0) =>
  i === 1 ? fmt(n) : i === 3 ? "₹" + fmt(n) : money(n);
export const pct = (n: number) => (n > 0 ? "+" : "") + n.toFixed(1) + "%";
export const sum = (v: number[]) => v.reduce((a, b) => a + b, 0);
export function route(q: string): Mode {
  if (
    /forecast|project|next|predict|future|outlook|what if|expect|will |estimate/i.test(
      q,
    )
  )
    return "forecast";
  if (/why|caus|reason|drove|driv|contribut|explain|behind|led to|rca/i.test(q))
    return "rca";
  return "answer";
}
export const metricOf = (q: string) =>
  /average|aov|avg/i.test(q)
    ? 3
    : /profit|margin/i.test(q)
      ? 2
      : /orders|order count/i.test(q)
        ? 1
        : 0;
export function reorder<T>(list: T[], from: number, to: number) {
  const a = [...list];
  a.splice(to, 0, ...a.splice(from, 1));
  return a;
}
const weights = names.map(
  (_, i) =>
    [20, 15, 12, 10, 8, 7, 6, 5, 4, 3, 2.8, 2.4, 2, 1.7, 1.6, 1.4, 1, 0.75][
      i
    ] ?? 0.6 * Math.exp((18 - i) * 0.12),
);
export function report(
  days: number,
  end = day(),
  region = "All India",
  product = 0,
) {
  const trend = Array.from({ length: days }, (_, i) => {
    const x = end - days + i;
    return (
      (61 +
        (28 * i) / days +
        8 * Math.sin(x * 0.61) +
        5 * Math.cos(x * 1.65) +
        3 * Math.sin(x * 3.28) +
        9 * Math.sin(x * 0.15)) *
      required(shares[product])
    );
  });
  const national = sum(trend);
  const states = names.map((name, i) => {
    const value = (national * required(weights[i])) / sum(weights);
    const change =
      [-8.4, 31.2, 22.6, 18.7, 14.4, 11.2, 24.8, 12.1, -3.6, 7.8][i] ??
      Math.sin(i) * 16 + 7;
    const prior = value / (1 + change / 100);
    return {
      name,
      value,
      prior,
      change,
      orders: Math.round((value * 100000) / (5300 + i * 74)),
      margin: 26.8 + (i % 7),
    };
  });
  const selected = states.filter(
    (s) => region === "All India" || s.name === region,
  );
  const total = sum(selected.map((s) => s.value)),
    before = sum(selected.map((s) => s.prior));
  const series = trend.map((n) => (n * total) / national);
  const change = (total / before - 1) * 100;
  const orders = Math.max(1, sum(selected.map((s) => s.orders)));
  const profit = sum(selected.map((s) => (s.value * s.margin) / 100));
  const values = [total, orders, profit, (total * 100000) / orders];
  const growth = [
    change,
    change - 3.2,
    change + 4.7,
    100 * ((100 + change) / (100 + change - 3.2) - 1),
  ];
  const lines = values.map((v, k) => {
    const curve = series.map((n, i) =>
      k === 3
        ? 1 + 0.055 * Math.cos(i * 1.7) + 0.04 * Math.sin(i)
        : n * (1 + 0.09 * Math.sin(i * k * 0.83)),
    );
    return curve.map((n) => (n * v * (k === 3 ? days : 1)) / sum(curve));
  });
  const prev = lines.map((line, k) => {
    const a = line.map(
      (_, i) => required(line[(i + 5) % days]) * (1 + 0.08 * Math.sin(i * 2.6)),
    );
    return a.map(
      (n) => (n * sum(line)) / sum(a) / (1 + required(growth[k]) / 100),
    );
  });
  return {
    total,
    before,
    series,
    states,
    change,
    days,
    end,
    region,
    product,
    values,
    growth,
    lines,
    prev,
    labels: series.map((_, i) => date(end - days + i)),
  };
}
export type Report = ReturnType<typeof report>;
export type Turn = {
  q: string;
  mode: Mode;
  end: number;
  days: number;
  region: string;
  product: number;
  metric: number;
};
export type Thread = { id: string; turns: Turn[]; star: boolean; at: number };
export type AlertRule = {
  id: string;
  k: number;
  threshold: number;
  above: boolean;
  enabled: boolean;
  region: string;
};
export function turn(q: string, p?: Turn): Turn {
  const detected = route(q);
  const mode =
    detected === "answer" &&
    p &&
    /^(and |what about|how about|same |now |in |show (it |a |the )?(as )?(table|chart)|just |only )/i.test(
      q,
    )
      ? p.mode
      : detected;
  const period = q.replace(/next (90 days|week|month|quarter)/gi, "");
  const region =
    names.find((n) => new RegExp("\\b" + n + "\\b", "i").test(q)) ??
    (/india|national|all states/i.test(q)
      ? "All India"
      : (p?.region ?? "All India"));
  const product = products.findIndex((n) =>
    q.toLowerCase().includes(n.toLowerCase()),
  );
  return {
    q,
    mode,
    end: p?.end ?? day(),
    region,
    product: product >= 0 ? product : (p?.product ?? 0),
    metric: /orders|revenue|sales|profit|avg|aov|average/i.test(q)
      ? metricOf(q)
      : (p?.metric ?? 0),
    days: /week|7 days/i.test(period)
      ? 7
      : /90 days|last quarter/i.test(period)
        ? 90
        : /yesterday|^1 day| 1 day/i.test(period)
          ? 1
          : /month|30 days/i.test(period)
            ? 30
            : (p?.days ?? 30),
  };
}
export function projection(r: Report, k: number, adjust = 0) {
  const base = required(r.values[k]) * (k === 3 ? 1 : 30 / r.days);
  const next = [1.03, 1.082, 1.14].map((x) => base * x * (1 + adjust / 100));
  return { base, next, total: sum(next) / (k === 3 ? 3 : 1) };
}

export const channels = ["Distribution", "Retail", "Direct", "Online"];
export function splitSeries(v: number[]) {
  const parts = v.map((n, i) => {
    const a = 0.41 + 0.1 * Math.sin(i * 0.53),
      b = 0.25 + 0.06 * Math.cos(i * 0.8),
      c = 0.2 + 0.04 * Math.cos(i * 0.46);
    const weights = [a, b, c, Math.max(0.02, 1 - a - b - c)];
    return weights.map((x) => (x * n) / sum(weights));
  });
  return channels.map((_, j) => parts.map((x) => required(x[j])));
}
export const portions = [0.64, 0.31, 0.16, -0.11];
export const bridge = (n: number) => portions.map((v) => v * n);
export const drivers = ["Order volume", "Discounts", "Returns", "Product mix"];

export function required<T>(value: T | undefined): T {
  if (value === undefined) throw new Error("Missing entry in preview dataset");
  return value;
}

export const colors = ["#215377", "#80b1ce", "#ffda9b", "#b85e50"];

export const chartTypes = [
  "Line",
  "Stacked columns",
  "Donut",
  "Treemap",
  "Heatmap",
  "Scatter",
  "Funnel",
  "Waterfall",
  "Driver bars",
] as const;
export type ChartType = (typeof chartTypes)[number];
export function chooseChart(question: string): ChartType {
  const text = question.toLowerCase();
  const named = chartTypes.find(
    (c) =>
      text.includes(c.toLowerCase() + " chart") ||
      text.includes(c.toLowerCase() + " graph"),
  );
  if (named) return named;
  if (/funnel|conversion|pipeline/.test(text)) return "Funnel";
  if (/scatter|correlat|versus|\bvs\b|relationship/.test(text))
    return "Scatter";
  if (/heat\s*map|intensity|busiest/.test(text)) return "Heatmap";
  if (/waterfall|bridge|why|drivers|drove|caused/.test(text))
    return "Waterfall";
  if (/stack|channel.*(time|daily|day|week)/.test(text))
    return "Stacked columns";
  if (/donut|doughnut|pie|mix|channels?|share/.test(text)) return "Donut";
  if (/tree\s*map|states?|markets?|across india|regions?/.test(text))
    return "Treemap";
  return "Line";
}
/** An average cannot be split by channel, so those charts fall back to the line. */
export function allowedChart(
  chart: ChartType,
  metric: number,
  region: string,
): ChartType {
  const byChannel =
    ["Donut", "Heatmap", "Stacked columns"].includes(chart) ||
    (chart === "Treemap" && region !== "All India");
  return metric === 3 && byChannel ? "Line" : chart;
}
