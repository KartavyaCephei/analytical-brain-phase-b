import { useEffect, useState, useRef, useLayoutEffect } from "react";
import { Link, useLocation } from "react-router";
import { useMe } from "../../api/auth";
import {
  Layers,
  House,
  SquarePen,
  MessagesSquare,
  PanelsTopLeft,
  Bell,
  Search,
  ArrowUpRight,
  ArrowRight,
  ArrowUp,
  ArrowDown,
  Plus,
  X,
  Check,
  ChevronDown,
  ChevronLeft,
  Grid2X2,
  Bookmark,
  Pin,
  GripVertical,
  Download,
  Copy,
  ChartSpline,
  Activity,
  ScanSearch,
  Maximize2,
  Minimize2,
  Trash2,
  Filter,
  CornerDownRight,
  PanelLeft,
  Printer,
  Store,
  LayoutDashboard,
  FileText,
  Columns2,
  type LucideIcon,
} from "lucide-react";
import {
  tableFeatures,
  useTable,
  createColumnHelper,
} from "@tanstack/react-table";
import {
  colors,
  required,
  pages,
  type Page,
  chartTypes,
  chooseChart,
  allowedChart,
  type ChartType,
  type Turn,
  type Thread,
  type AlertRule,
  day,
  date,
  metrics,
  money,
  display,
  pct,
  fmt,
  prompts,
  modes,
  turn,
  report,
  projection,
  channels,
  splitSeries,
  bridge,
  drivers,
  portions,
  names,
  products,
  reorder,
  sum,
} from "./model";
import { AnswerPlot, Flow, Line, Drivers, Fan } from "./plots";
import "./questions.css";
import { CaseList, CaseScreen } from "./states/CaseScreen";
import { caseHash } from "./states/cases";

const screens: { page: Page; title: string; Icon: LucideIcon }[] = [
  { page: "home", title: "Daily brief", Icon: House },
  { page: "ask", title: "Ask Cephei", Icon: SquarePen },
  { page: "working", title: "Analysis in progress", Icon: Activity },
  { page: "answer", title: "Answer", Icon: FileText },
  { page: "rca", title: "Root cause", Icon: ScanSearch },
  { page: "forecast", title: "Forecast", Icon: ChartSpline },
  { page: "history", title: "Conversations", Icon: MessagesSquare },
  { page: "boards", title: "Dashboards", Icon: PanelsTopLeft },
  { page: "build", title: "Dashboard studio", Icon: Columns2 },
  { page: "dashboard", title: "Pinned dashboard", Icon: Pin },
];
const tabs: { page: Page; label: string; Icon: LucideIcon; covers: Page[] }[] =
  [
    { page: "home", label: "Home", Icon: House, covers: ["markets", "alerts"] },
    {
      page: "ask",
      label: "Ask",
      Icon: SquarePen,
      covers: ["answer", "rca", "forecast", "working"],
    },
    {
      page: "boards",
      label: "Dashboards",
      Icon: PanelsTopLeft,
      covers: ["build", "dashboard"],
    },
  ];
const timestamp = () => Date.now();
const uuid = () => crypto.randomUUID();
const today = day();
const examples = Object.values(prompts).map((q) => turn(q));
const initial: Thread[] = examples.map((a, i) => ({
  id: a.mode,
  turns: [a],
  at: Date.now() - 3600000 * (1 + 19 * i),
  star: i === 1,
}));
const types = [
  "Trend",
  "Channels",
  "Performance",
  "Contributors",
  "Outlook",
  "Markets",
  "Metric",
] as const;
type Kind = (typeof types)[number];
type Tile = {
  id: string;
  kind: Kind;
  a: Turn;
  chart?: ChartType;
  wide?: boolean;
  adjust?: number;
};
type Board = { id: string; title: string; tiles: Tile[]; updated: number };
const tile = (kind: Kind, a = required(examples[0]), adjust = 0): Tile => ({
  id: uuid(),
  kind,
  a,
  adjust,
});
const blockCount = (b: Board) =>
  String(b.tiles.length) + (b.tiles.length === 1 ? " block" : " blocks");
const defaults: Board[] = [
  {
    id: "one",
    title: "Sales overview",
    tiles: [
      tile("Channels"),
      tile("Trend"),
      tile("Performance"),
      tile("Contributors", required(examples[1])),
    ],
    updated: today,
  },
  {
    id: "two",
    title: "Market reach",
    tiles: [{ ...tile("Markets"), wide: true }],
    updated: today - 2,
  },
  {
    id: "three",
    title: "Quarterly plan",
    tiles: [tile("Outlook", required(examples[2])), tile("Metric")],
    updated: today - 4,
  },
];
const rules: AlertRule[] = [
  {
    id: "1",
    region: "Maharashtra",
    threshold: 500,
    k: 0,
    above: false,
    enabled: true,
  },
  {
    id: "2",
    region: "All India",
    threshold: 50000,
    k: 1,
    above: true,
    enabled: true,
  },
];
const calc = (a: Turn) => report(a.days, a.end, a.region, a.product);
const price = (n: number, k: number) =>
  (n < 0 ? "−" : "+") + display(Math.abs(n), k);
function useSaved<T>(key: string, v: T): [T, (x: T) => void] {
  const [value, set] = useState<T>(() => {
    try {
      return (JSON.parse(localStorage.getItem(key) ?? "null") as T | null) ?? v;
    } catch {
      return v;
    }
  });
  return [
    value,
    (x) => {
      set(x);
      try {
        localStorage.setItem(key, JSON.stringify(x));
      } catch {
        /* Storage unavailable. Keep updates in memory. */
      }
    },
  ];
}
function Delta({ n }: { n: number }) {
  return (
    <span
      className={"text-[13px] font-medium " + (n < 0 ? "text-err" : "text-ok")}
    >
      {pct(n)}
    </span>
  );
}
function Seg({
  opts,
  value,
  set,
}: {
  opts: string[];
  value: number;
  set: (n: number) => void;
}) {
  return (
    <div className="seg">
      {opts.map((x, i) => (
        <button
          key={x}
          aria-pressed={value === i}
          className={value === i ? "chosen" : ""}
          onClick={() => {
            set(i);
          }}
        >
          {x}
        </button>
      ))}
    </div>
  );
}
function Select({
  options,
  value,
  set,
  label,
}: {
  options: string[];
  value: string;
  set: (s: string) => void;
  label: string;
}) {
  return (
    <select
      aria-label={label}
      className="max-w-full"
      value={value}
      onChange={(e) => {
        set(e.target.value);
      }}
    >
      {options.map((x) => (
        <option key={x}>{x}</option>
      ))}
    </select>
  );
}
function saveCSV(title: string, rows: string[][]) {
  const a = document.createElement("a");
  a.href = URL.createObjectURL(
    new Blob(
      [
        "\ufeff" +
          rows
            .map((r) =>
              r.map((s) => '"' + s.replaceAll('"', '""') + '"').join(","),
            )
            .join("\r\n"),
      ],
      { type: "text/csv" },
    ),
  );
  a.download = title + ".csv";
  a.click();
  setTimeout(() => {
    URL.revokeObjectURL(a.href);
  }, 500);
}
type Entry = { name: string; values: number[]; k: number };
const features = tableFeatures({});
const col = createColumnHelper<typeof features, Entry>();
const columns = col.columns([
  col.accessor("name", { header: "Name" }),
  col.accessor("values", { header: "Values" }),
]);
function Sheet({
  a,
  kind,
  adjust = 0,
  open,
}: {
  a: Turn;
  kind: Kind;
  adjust?: number;
  open?: (s: string) => void;
}) {
  const [sort, set] = useState(-1),
    [asc, flip] = useState(false),
    [all, more] = useState(false);
  const r = calc(a),
    k = a.metric,
    forecast = kind === "Outlook",
    root = kind === "Contributors",
    market = kind === "Markets",
    f = projection(r, k, adjust);
  const titles = forecast
    ? ["Period", "Low", "Expected", "High", "vs base"]
    : root
      ? ["Factor", "Impact", "Share"]
      : market
        ? ["Market", "Previous", "Revenue", "Change"]
        : ["Metric", "Previous", "Current", "Difference", "Change"];
  const v = required(r.values[k]),
    delta = v - v / (1 + required(r.growth[k]) / 100);
  const rows: Entry[] = forecast
    ? f.next.map((n, i) => ({
        name: date(a.end + i * 30) + " – " + date(a.end + i * 30 + 29),
        values: [n * 0.9, n, n * 1.1, 100 * (n / f.base - 1)],
        k,
      }))
    : root
      ? bridge(delta).map((n, i) => ({
          name: required(drivers[i]),
          values: [n, required(portions[i]) * 100],
          k,
        }))
      : market
        ? r.states.map((s) => ({
            name: s.name,
            k: 0,
            values: [s.prior, s.value, s.change],
          }))
        : metrics.map((name, i) => {
            const v = required(r.values[i]),
              p = v / (1 + required(r.growth[i]) / 100);
            return { name, k: i, values: [p, v, v - p, required(r.growth[i])] };
          });
  if (sort >= 0)
    rows.sort(
      (a, b) =>
        (asc ? 1 : -1) *
        (sort === 0
          ? a.name.localeCompare(b.name)
          : required(a.values[sort - 1]) - required(b.values[sort - 1])),
    );
  const table = useTable({
    features,
    columns,
    data: rows,
    getRowId: (r) => r.name,
  });
  function formatted(row: Entry) {
    return [
      row.name,
      ...row.values.map((v, i) =>
        i === row.values.length - 1
          ? pct(v)
          : root || (!forecast && !market && i === 2)
            ? price(v, row.k)
            : display(v, row.k),
      ),
    ];
  }
  return (
    <div className="min-w-0">
      <div className="overflow-auto max-h-[400px] rounded-t-lg">
        <table className="w-full text-[13px]">
          <thead>
            <tr>
              {titles.map((x, i) => (
                <th
                  key={x}
                  aria-sort={
                    sort !== i ? "none" : asc ? "ascending" : "descending"
                  }
                >
                  <button
                    className="inline-flex items-center gap-1"
                    onClick={() => {
                      flip(i === sort ? !asc : i === 0);
                      set(i);
                    }}
                  >
                    {x}
                    {sort === i ? (
                      asc ? (
                        <ArrowUp size={12} />
                      ) : (
                        <ArrowDown size={12} />
                      )
                    ) : (
                      <ChevronDown size={12} />
                    )}
                  </button>
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {table
              .getRowModel()
              .rows.slice(0, all ? 36 : 5)
              .map(({ original: row }, j) => (
                <tr
                  key={row.name}
                  className="animate-rise"
                  style={{ animationDelay: String(Math.min(j, 6) * 50) + "ms" }}
                >
                  {formatted(row).map((s, i) => (
                    <td
                      key={i}
                      className={i === (root ? 1 : 2) ? "font-semibold" : ""}
                    >
                      {!i && market && open ? (
                        <button
                          className="link"
                          onClick={() => {
                            open(s);
                          }}
                        >
                          {s}
                        </button>
                      ) : i === titles.length - 1 ? (
                        <span className="inline-flex items-center gap-2">
                          <span className="hidden sm:inline-block h-1 w-10 rounded bg-neutral-100">
                            <span
                              className="block origin-left h-full rounded animate-qa-fill"
                              style={{
                                background:
                                  required(row.values.at(-1)) < 0
                                    ? required(colors[3])
                                    : required(colors[0]),
                                width:
                                  String(
                                    Math.min(
                                      100,
                                      Math.abs(required(row.values.at(-1))) *
                                        (root ? 1.4 : 3),
                                    ),
                                  ) + "%",
                              }}
                            />
                          </span>
                          <Delta n={required(row.values.at(-1))} />
                        </span>
                      ) : (
                        s
                      )}
                    </td>
                  ))}
                </tr>
              ))}
          </tbody>
        </table>
      </div>
      <div className="split pt-2 text-xs text-muted">
        {market ? (
          <button
            className="link"
            onClick={() => {
              more(!all);
            }}
          >
            {all ? "Top five" : "All 36 markets"}
          </button>
        ) : (
          <span>
            {forecast
              ? "Range assumes ±10% demand"
              : root
                ? "Share of net movement"
                : "Previous period · " +
                  date(a.end - 2 * a.days) +
                  " – " +
                  date(a.end - a.days - 1)}
          </span>
        )}
        <button
          className="link text-xs"
          onClick={() => {
            saveCSV(kind, [titles, ...rows.map(formatted)]);
          }}
        >
          <Download size={13} />
          CSV
        </button>
      </div>
    </div>
  );
}
function OutlookChart({ t, adjust }: { t: Turn; adjust: number }) {
  const [columns, setColumns] = useState(/bar|column/i.test(t.q));
  return (
    <>
      <Seg
        opts={["Demand range", "Columns"]}
        value={Number(columns)}
        set={(i) => {
          setColumns(i === 1);
        }}
      />
      <Fan r={calc(t)} k={t.metric} adjust={adjust} columns={columns} />
      <div className="sub text-center">
        {columns
          ? "Low, expected and high estimates · ±10% demand range"
          : "Modeled history · Dashed projection · ±10% demand range"}
      </div>
    </>
  );
}
function defaultAnswerChart(t: Turn): ChartType {
  const suggested = chooseChart(t.q);
  return t.mode === "rca" && suggested === "Line"
    ? "Waterfall"
    : allowedChart(suggested, t.metric, t.region);
}

function AnswerEvidence({ turns }: { turns: Turn[] }) {
  const [index, choose] = useState(turns.length - 1);
  const turn = required(turns[index]);
  const metric = required(metrics[turn.metric]);
  const formula = required(
    [
      "Add up net invoice values.",
      "Count unique invoices.",
      "Subtract cost of goods from revenue.",
      "Divide revenue by the number of orders.",
    ][turn.metric],
  );
  const method =
    turn.mode === "forecast"
      ? "Apply growth assumptions of 3%, 8.2%, and 14% to the monthly baseline, then apply any demand adjustment shown in the answer."
      : turn.mode === "rca"
        ? "Allocate the period change using preset weights for order volume, discounts, returns, and product mix. These are illustrative estimates."
        : "Compare the selected period with the immediately preceding period of equal length.";
  const chart = defaultAnswerChart(turn);
  const forecast = turn.mode === "forecast";
  const byState =
    !forecast && chart === "Treemap" && turn.region === "All India";
  const byChannel =
    !forecast &&
    (["Stacked columns", "Donut", "Heatmap"].includes(chart) ||
      (chart === "Treemap" && !byState));
  const daily =
    !forecast &&
    ["Line", "Heatmap", "Stacked columns", "Scatter"].includes(chart);
  const dimensions = [
    "period",
    ...(byState ? ["m.state"] : []),
    ...(daily ? ["s.invoice_date"] : []),
    ...(byChannel ? ["s.channel"] : []),
  ];
  const expression = required(
    [
      "SUM(s.net_amount)",
      "COUNT(DISTINCT s.order_id)",
      "SUM(s.net_amount - s.cost_amount)",
      "SUM(s.net_amount) / NULLIF(COUNT(DISTINCT s.order_id), 0)",
    ][turn.metric],
  );
  const product = required(products[turn.product]);
  const marketJoin = byState || turn.region !== "All India";
  const productJoin = turn.product !== 0;
  const joins = [
    ...(marketJoin
      ? [
          {
            sql: "JOIN sales.markets m ON m.id = s.market_id",
            why:
              "Match each line to one market for the state " +
              (byState ? "breakdown." : "filter."),
          },
        ]
      : []),
    ...(productJoin
      ? [
          {
            sql: "JOIN sales.products p ON p.id = s.product_id",
            why:
              "Use the product category to restrict sales to " + product + ".",
          },
        ]
      : []),
  ];
  const start = turn.end - turn.days;
  const first = forecast ? start : start - turn.days;
  const period = forecast
    ? "'Baseline'"
    : "CASE WHEN s.invoice_date >= :current_start THEN 'Current' ELSE 'Previous' END";
  const extra =
    chart === "Scatter" && !forecast
      ? turn.metric === 1
        ? ", SUM(s.net_amount) AS revenue"
        : ", COUNT(DISTINCT s.order_id) AS orders"
      : "";
  // Display-only SQL. Identifiers and expressions come from the preview's fixed options.
  const sql = [
    "SELECT " + period + " AS period,",
    ...dimensions.slice(1).map((column) => "       " + column + ","),
    "       " + expression + " AS metric_value" + extra,
    "FROM sales.invoice_lines s",
    ...joins.map((join) => join.sql),
    "WHERE s.invoice_date >= :start_date",
    "  AND s.invoice_date < :end_date",
    ...(turn.region !== "All India" ? ["  AND m.state = :state"] : []),
    ...(productJoin ? ["  AND p.category = :category"] : []),
    "GROUP BY " + dimensions.join(", "),
    "ORDER BY period, metric_value DESC",
    "LIMIT 1000",
  ].join("\n");
  const bindings = [
    ["start_date", date(first, true)],
    ["end_date", date(turn.end, true)],
    ...(!forecast ? [["current_start", date(start, true)]] : []),
    ...(turn.region !== "All India" ? [["state", turn.region]] : []),
    ...(productJoin ? [["category", product]] : []),
  ];
  const mapping = forecast
    ? "Use the baseline to project three 30-day periods and show the low and high demand estimates."
    : required(
        {
          Treemap:
            "Size each rectangle by " +
            metric.toLowerCase() +
            " for each " +
            (byState ? "state." : "channel."),
          Line: "Plot invoice dates against daily values and align the prior period by day number.",
          Donut:
            "Divide each channel total by the overall total to show its share.",
          "Stacked columns":
            "Stack channel values for each invoice date to show the daily mix.",
          Heatmap:
            "Map date and channel to the grid and use color intensity for the value.",
          Scatter:
            "Plot daily orders horizontally and " +
            (turn.metric === 1 ? "revenue" : metric.toLowerCase()) +
            " vertically to compare the two measures.",
          Funnel:
            "Estimate visits, carts and checkouts from order counts using the preview ratios.",
          Waterfall:
            "Start at the previous total and show the estimated effect of each driver on the current total.",
          "Driver bars":
            "Compare the signed contribution of each estimated driver to the period change.",
        }[chart],
      );
  const steps = [
    {
      title: "Interpret the question",
      facts: [
        ["Metric", metric + " · " + formula],
        [
          "Dimensions",
          dimensions.join(" · ") +
            " — " +
            (forecast
              ? "Establish the historical baseline."
              : "Compare equivalent periods at the level shown in the chart."),
        ],
      ],
      milliseconds: 420,
      costUnits: 6,
      model: "GPT-4.1 mini",
      selection: modes[turn.mode],
      why: "The preview uses rule-based intent detection and carries forward relevant context from the conversation.",
    },
    {
      title: "Set the data scope",
      facts: [
        [
          "Tables and columns",
          [
            "sales.invoice_lines · invoice_date, " +
              [
                ...new Set(
                  [
                    ...expression.matchAll(/s\.(\w+)/g),
                    ...extra.matchAll(/s\.(\w+)/g),
                  ]
                    .map((match) => match[1])
                    .concat(
                      marketJoin ? ["market_id"] : [],
                      productJoin ? ["product_id"] : [],
                      byChannel ? ["channel"] : [],
                    ),
                ),
              ].join(", ") +
              " — Source of dated sales transactions.",
            ...(marketJoin ? ["sales.markets · id, state"] : []),
            ...(productJoin ? ["sales.products · id, category"] : []),
          ].join("\n"),
        ],
        [
          "Joins",
          joins.length
            ? joins.map((join) => join.sql + "\n" + join.why).join("\n")
            : "Invoice lines contain all selected fields, so a single table is sufficient.",
        ],
        [
          "Filters",
          turn.region +
            " · " +
            product +
            " · " +
            date(first, true) +
            " – " +
            date(turn.end - 1, true) +
            "\n" +
            (forecast
              ? "Use complete days to form the baseline."
              : "Include the prior " +
                String(turn.days) +
                " days for comparison."),
        ],
      ],
      milliseconds: 1080,
      costUnits: 24,
      model: "GPT-4.1",
      selection: [
        turn.region,
        required(products[turn.product]),
        date(turn.end - turn.days, true) + " – " + date(turn.end - 1, true),
      ].join(" · "),
      why: "The preview uses the requested or inherited filters. When none are specified, it defaults to all India, all products, and the last 30 complete days.",
    },
    {
      title: "Calculate the result",
      facts: [
        ["Metric expression", expression],
        ["Sample SQL", sql],
        [
          "Parameters",
          bindings
            .map(([key, value]) => ":" + String(key) + " = " + String(value))
            .join(" · ") + " (end date exclusive)",
        ],
      ],
      milliseconds:
        turn.mode === "rca" ? 3540 : turn.mode === "forecast" ? 4320 : 1960,
      costUnits:
        turn.mode === "rca" ? 152 : turn.mode === "forecast" ? 186 : 91,
      model: "GPT-5",
      selection: metric,
      why: method,
    },
    {
      title: "Choose the initial chart",
      facts: [["Chart mapping", mapping]],
      milliseconds: 380,
      costUnits: 5,
      model: "GPT-4.1 mini",
      selection:
        turn.mode === "forecast"
          ? /bar|column/i.test(turn.q)
            ? "Scenario columns"
            : "Demand range"
          : defaultAnswerChart(turn),
      why: "The initial view reflects the question type and selected metric.",
    },
  ];
  const seconds = (ms: number) => (ms / 1000).toFixed(2) + " s";
  const usd = (units: number) => "$" + (units / 10000).toFixed(4);
  return (
    <section aria-label="Evidence">
      {turns.length > 1 ? (
        <select
          aria-label="Choose answer"
          className="mb-4 w-full truncate rounded-lg border border-border bg-page p-3"
          value={index}
          onChange={(event) => {
            choose(Number(event.target.value));
          }}
        >
          {turns.map((item, i) => (
            <option key={i} value={i}>
              {i === 0 ? "Original" : "Follow-up " + String(i)} · {item.q}
            </option>
          ))}
        </select>
      ) : (
        <p className="mb-4 rounded-lg bg-brand-soft px-4 py-3 font-medium wrap-anywhere">
          {turn.q}
        </p>
      )}
      <div className="split">
        <div>
          <h3>How this answer was built</h3>
          <p className="sub mt-1">
            Simulated data, SQL, times, costs and models
          </p>
        </div>
        <dl className="flex gap-6 tabular-nums">
          <div>
            <dt className="text-xs text-muted">Total time</dt>
            <dd className="text-lg font-semibold text-brand">
              {seconds(sum(steps.map((step) => step.milliseconds)))}
            </dd>
          </div>
          <div>
            <dt className="text-xs text-muted">Total cost (USD)</dt>
            <dd className="text-lg font-semibold text-brand">
              {usd(sum(steps.map((step) => step.costUnits)))}
            </dd>
          </div>
        </dl>
      </div>
      <div className="mt-5 hidden grid-cols-[1fr_115px_72px_126px] rounded-lg bg-subtle px-3 py-2 text-xs font-medium text-muted md:grid">
        <span>Step and selection</span>
        <span>Time</span>
        <span>Cost</span>
        <span>Model</span>
      </div>
      <ol key={index} className="divide-y divide-border">
        {steps.map((step) => (
          <li key={step.title}>
            <details className="group">
              <summary className="grid list-none gap-y-3 rounded-lg px-3 py-4 hover:bg-page md:grid-cols-[1fr_115px_72px_126px] md:items-center">
                <span className="flex items-start gap-2 pr-3">
                  <ChevronDown className="mt-1 size-4 text-brand transition-transform group-open:rotate-180" />
                  <span>
                    <strong className="font-medium">{step.title}</strong>
                    <span className="mt-1 block text-xs text-muted">
                      {step.selection}
                    </span>
                  </span>
                </span>
                <span className="grid grid-cols-[1fr_70px_1.4fr] gap-1 text-xs tabular-nums md:contents">
                  {[
                    ["Time", seconds(step.milliseconds)],
                    ["Cost", usd(step.costUnits)],
                    ["Model", step.model],
                  ].map(([label, value]) => (
                    <span key={label}>
                      <span className="mb-1 block text-muted md:sr-only">
                        {label}
                      </span>
                      <span>{value}</span>
                    </span>
                  ))}
                </span>
              </summary>
              <div className="mb-4 rounded-lg border-l-2 border-brand bg-page p-4 text-sm">
                <p>{step.why}</p>
                <dl className="mt-3 space-y-3">
                  {step.facts.map(([label, value]) => (
                    <div key={label}>
                      <dt className="mb-1 text-xs font-semibold text-brand">
                        {label}
                      </dt>
                      <dd className="whitespace-pre-line wrap-anywhere">
                        {label === "Sample SQL" ? (
                          <pre className="whitespace-pre-wrap wrap-anywhere rounded-lg border border-border bg-white p-3 text-xs leading-5">
                            <code>{value}</code>
                          </pre>
                        ) : (
                          value
                        )}
                      </dd>
                    </div>
                  ))}
                </dl>
              </div>
            </details>
          </li>
        ))}
      </ol>
    </section>
  );
}
function ChartPicker({
  t,
  pin,
}: {
  t: Turn;
  pin: (kind: ChartType) => React.ReactNode;
}) {
  const options = chartTypes.filter(
    (x) => allowedChart(x, t.metric, t.region) === x,
  );
  const auto = defaultAnswerChart(t);
  const [choice, setChoice] = useState<ChartType>(auto);
  const title =
    choice === "Funnel"
      ? "Order conversion"
      : choice === "Scatter"
        ? "Orders and " +
          (t.metric === 1
            ? "revenue"
            : required(metrics[t.metric]).toLowerCase())
        : choice === "Waterfall" || choice === "Driver bars"
          ? "What moved the number"
          : choice === "Treemap" && t.region === "All India"
            ? required(metrics[t.metric]) + " by market"
            : choice === "Line"
              ? "Daily " + required(metrics[t.metric]).toLowerCase()
              : required(metrics[t.metric]) + " by channel";
  return (
    <section className="my-5 min-w-0 rounded-2xl border border-border bg-white p-4 sm:p-5">
      <div className="split mb-4">
        <h3>{title}</h3>
        <div className="row">
          <Select
            label="Chart type"
            options={options}
            value={choice}
            set={(v) => {
              setChoice(options.find((c) => c === v) ?? auto);
            }}
          />
          {pin(choice)}
        </div>
      </div>
      <AnswerPlot r={calc(t)} k={t.metric} kind={choice} />
    </section>
  );
}
export default function Questions() {
  const { data } = useMe();
  if (!data)
    return (
      <div role="status" className="p-8">
        Opening workspace…
      </div>
    );
  const workspace = data.tenant_id + "/" + data.user_id;
  return <Workspace key={workspace} workspace={workspace} />;
}
function Workspace({ workspace }: { workspace: string }) {
  const locationState: unknown = useLocation().state;
  const draft =
    locationState &&
    typeof locationState === "object" &&
    "question" in locationState &&
    typeof locationState.question === "string"
      ? locationState.question
      : "";
  function useStored<T>(key: string, initial: T) {
    return useSaved("cephei-preview/" + workspace + "/" + key, initial);
  }
  const [path, change] = useState(location.hash);
  const [, key] = path.slice(1).split("/");
  const caseId = path.startsWith("#case/") ? (key ?? "") : null;
  const page =
    pages.find((x) => x === required(path.slice(1).split("/")[0])) ?? "ask";
  const [threads, store] = useStored("threads", initial),
    [savedBoards, keep] = useStored("boards", defaults),
    [pin, pinIt] = useStored("pin", "one"),
    [landing, land] = useStored("start", ""),
    [alerts, watch] = useStored("alerts", rules);
  // Saved dashboards may hold block kinds that no longer exist.
  const boards = savedBoards.map((b) => ({
    ...b,
    tiles: b.tiles.filter((t) => types.includes(t.kind)),
  }));
  const [modal, pop] = useState(""),
    [toast, tell] = useState(""),
    [query, type] = useState(draft),
    [search, find] = useState("");
  const [days, period] = useState(30),
    [region, area] = useState("Maharashtra"),
    [tab, select] = useState(0),
    [step, advance] = useState(0),
    [focus, highlight] = useState(-1),
    [adjust, tune] = useState(0);
  const [pending, pick] = useState<Tile>(),
    [title, name] = useState(""),
    [drag, hold] = useState<Tile>(),
    [rule, editRule] = useState(required(rules[0])),
    [now, update] = useState(today);
  const [filter, scope] = useStored<
    Record<string, { region: string; days: number; product: number }>
  >("scope", {});
  const [product, category] = useState(0);
  const thread =
    threads.find((t) => t.id === key) ??
    initial.find((t) => t.id === page) ??
    required(threads[0]);
  const a = required(thread.turns.at(-1)),
    r = calc(a),
    k = a.metric;
  const board =
    boards.find((b) => b.id === (key || pin)) ?? required(boards[0]);
  const filters = filter[board.id] ?? {
    region: "Original markets",
    days: 0,
    product: -1,
  };
  const national = report(days, now, "All India", product);
  const answering = ["answer", "rca", "forecast"].includes(page);
  function go(p: Page, id = "") {
    const target = "#" + p + (id ? "/" + id : "");
    if (location.hash === target) {
      if (p === "markets" || p === "alerts")
        document
          .getElementById(p === "markets" ? "markets" : "watchlist")
          ?.scrollIntoView();
      else if (p !== "working") window.scrollTo(0, 0);
    } else location.assign(target);
    pop("");
  }
  useEffect(() => {
    if (!location.hash && landing && !draft)
      location.assign("#dashboard/" + landing);
    function hash() {
      change(location.hash);
      pop("");
      type("");
      find("");
      select(0);
      advance(0);
      tune(0);
      highlight(-1);
      if (
        !/^#(working|answer|rca|forecast|markets|alerts)(\/|$)/.test(
          location.hash,
        )
      )
        window.scrollTo(0, 0);
    }
    function press(e: KeyboardEvent) {
      if (e.key === "Escape") pop("");
      if ((e.ctrlKey || e.metaKey) && e.key === "k") {
        e.preventDefault();
        pop("history");
      }
    }
    window.addEventListener("hashchange", hash);
    window.addEventListener("keydown", press);
    const timer = setInterval(() => {
      update(day());
    }, 30000);
    return () => {
      window.removeEventListener("hashchange", hash);
      window.removeEventListener("keydown", press);
      clearInterval(timer);
    };
  }, [draft, landing]);
  useEffect(() => {
    if (!toast) return;
    const t = setTimeout(() => {
      tell("");
    }, 2200);
    return () => {
      clearTimeout(t);
    };
  }, [toast]);
  useEffect(() => {
    if (page !== "working") return;
    let i = 0;
    const t = setInterval(() => {
      if (++i === 4) {
        clearInterval(t);
        go(a.mode, thread.id);
      } else advance(i);
    }, 1150);
    return () => {
      clearInterval(t);
    };
  }, [path, page, a.mode, thread.id]);
  function ask(q: string, follow = false) {
    if (!q.trim()) return;
    const next = turn(q.trim(), follow ? a : undefined);
    const id = follow ? thread.id : uuid();
    store([
      {
        id,
        turns: [...(follow ? thread.turns : []), next],
        star: follow && thread.star,
        at: timestamp(),
      },
      ...threads.filter((t) => t.id !== id),
    ]);
    change("#working/" + id);
    advance(0);
    go("working", id);
  }
  function save(b: Board) {
    keep(boards.map((v) => (v.id === b.id ? { ...b, updated: now } : v)));
  }
  function add(b: Board, t: Tile) {
    save({ ...b, tiles: [...b.tiles, { ...t, id: uuid() }] });
    tell("Added to " + b.title);
    pop("");
    hold(undefined);
  }
  function create() {
    const b: Board = {
      id: uuid(),
      title: title.trim(),
      tiles: pending ? [pending] : [],
      updated: now,
    };
    keep([...boards, b]);
    pick(undefined);
    go("build", b.id);
  }
  function newBoard(t?: Tile) {
    name("");
    pick(t);
    pop("new");
  }
  function openMarket(s: string) {
    area(s);
    go("markets");
  }
  function star(t: Thread) {
    store(threads.map((x) => (x.id === t.id ? { ...x, star: !x.star } : x)));
  }
  function attach(kind: Kind, source = a, chart?: ChartType) {
    const v = tile(kind, source, adjust);
    if (chart) v.chart = chart;
    return (
      <button
        draggable
        className="icon noprint cursor-grab"
        title={"Save " + (chart ?? kind) + " to dashboard"}
        onDragStart={(e) => {
          e.dataTransfer.setData("text/plain", kind);
          hold(v);
        }}
        onDragEnd={() => {
          hold(undefined);
        }}
        onClick={() => {
          pick(v);
          pop("save");
        }}
      >
        <Pin size={15} />
      </button>
    );
  }
  function composer(follow = false) {
    const preview = query.trim() ? turn(query, follow ? a : undefined) : null;
    return (
      <form
        className="bg-white border border-neutral-300 shadow-[0_6px_26px_#1618190a] rounded-2xl focus-within:border-neutral-500 p-3"
        onSubmit={(e) => {
          e.preventDefault();
          ask(query, follow);
        }}
      >
        <div className="row gap-3">
          <Layers size={18} className="ml-1" />
          <textarea
            rows={1}
            value={query}
            onChange={(e) => {
              type(e.target.value);
            }}
            aria-label="Your question"
            className="flex-1 min-w-0 resize-none [field-sizing:content] max-h-32 text-[15px] leading-6"
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.shiftKey) {
                e.preventDefault();
                e.currentTarget.form?.requestSubmit();
              }
            }}
            placeholder={
              follow
                ? "Ask a follow-up…"
                : "Ask a question about your business…"
            }
          />
          <button
            className="dark size-9 p-0 rounded-xl"
            aria-label="Send question"
            disabled={!query.trim()}
          >
            <ArrowUp size={18} />
          </button>
        </div>
        {(preview || follow) && (
          <div className="wrap text-xs text-muted pl-1 pt-2">
            <CornerDownRight size={13} />
            {preview ? modes[preview.mode] : "In context"} ·{" "}
            {(preview ?? a).region} · {required(metrics[(preview ?? a).metric])}{" "}
            · {required(products[(preview ?? a).product])} ·{" "}
            {(preview ?? a).days}d
          </div>
        )}
      </form>
    );
  }
  const range = (
    <Select
      label="Period"
      options={["7 days", "30 days", "90 days"]}
      value={String(days) + " days"}
      set={(s) => {
        period(parseInt(s));
      }}
    />
  );
  function home() {
    const d = report(days, now),
      groups = splitSeries(d.series);
    return (
      <>
        <div className="split mb-6">
          <div>
            <div className="cap mb-2">{date(now, true)} · India</div>
            <h1>Daily brief</h1>
          </div>
          <div className="wrap">
            <button
              className="btn"
              onClick={() => {
                document.getElementById("markets")?.scrollIntoView();
              }}
            >
              <Store size={15} />
              Markets
            </button>
            <button
              className="btn"
              onClick={() => {
                document.getElementById("watchlist")?.scrollIntoView();
              }}
            >
              <Bell size={15} />
              Watchlist
            </button>
            {range}
            <button
              className="dark"
              onClick={() => {
                go("ask");
              }}
            >
              <SquarePen size={15} />
              Ask Cephei
            </button>
          </div>
        </div>
        <div className="grid xl:grid-cols-[1.85fr_1fr] gap-6 lg:gap-10">
          <section className="min-w-0">
            <div className="split border-t-2 border-ink pt-4">
              <div>
                <div className="sub">
                  Net revenue{" "}
                  <span className="ml-2">
                    <Delta n={d.change} />
                  </span>
                </div>
                <div className="num mt-1">{money(d.total)}</div>
              </div>
              <Seg opts={["Flow", "Columns"]} value={tab} set={select} />
            </div>
            <Flow r={d} bars={!!tab} active={focus} h={275} />
            <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 mt-3">
              {groups.map((v, i) => (
                <button
                  className={
                    "text-left border-l-2 px-3 py-1 " +
                    (focus === i ? "bg-subtle" : "hover:bg-subtle")
                  }
                  style={{ borderColor: required(colors[i]) }}
                  key={i}
                  onClick={() => {
                    highlight(focus === i ? -1 : i);
                  }}
                >
                  <div className="sub">{required(channels[i])}</div>
                  <b className="font-semibold">{money(sum(v))}</b>
                </button>
              ))}
            </div>
          </section>
          <section className="border-t-2 border-ink pt-4">
            <div className="split">
              <h2>In focus</h2>
              <span className="sub">Last {days} days</span>
            </div>
            {[
              "Maharashtra lost " +
                money(
                  required(d.states[0]).prior - required(d.states[0]).value,
                ),
              "Karnataka led growth at 31.2%",
              "Next quarter could reach " + money(projection(d, 0).total),
            ].map((v, i) => (
              <button
                className="group w-full text-left rule py-5 hover:bg-subtle"
                key={v}
                onClick={() => {
                  ask(
                    required(
                      [
                        prompts.rca,
                        "Show sales in Karnataka",
                        prompts.forecast,
                      ][i],
                    ) +
                      " Based on the last " +
                      String(days) +
                      " days",
                  );
                }}
              >
                <div className="row mb-2 cap">
                  <span
                    className="size-2 rounded-full"
                    style={{ background: required(colors[[3, 0, 2][i] ?? 0]) }}
                  />
                  {required(["Decline", "Growth", "Projection"][i])}
                  <ArrowUpRight
                    size={16}
                    className="ml-auto group-hover:translate-x-1 transition"
                  />
                </div>
                <div className="display text-[24px]">{v}</div>
                <p className="sub mt-2">
                  {required(
                    [
                      "Lower order volume explains 64% of the drop.",
                      "The second largest market reached " +
                        money(required(d.states[1]).value) +
                        ".",
                      "Explore the effect of changing demand.",
                    ][i],
                  )}
                </p>
              </button>
            ))}
          </section>
        </div>
        <div className="grid md:grid-cols-3 gap-6 mt-8">
          {metrics.slice(1).map((m, i) => (
            <button
              className="text-left border-t border-neutral-300 pt-4 hover:bg-subtle"
              key={m}
              onClick={() => {
                ask("Show " + m + " over the last " + String(days) + " days");
              }}
            >
              <div className="split">
                <span className="font-medium">{m}</span>
                <Delta n={required(d.growth[i + 1])} />
              </div>
              <div className="row mt-1">
                <span className="num">
                  {display(required(d.values[i + 1]), i + 1)}
                </span>
                <div className="flex-1 min-w-0">
                  <Line r={d} k={i + 1} small h={52} />
                </div>
              </div>
            </button>
          ))}
        </div>
        <section
          id="watchlist"
          className="mt-8 scroll-mt-20 lg:scroll-mt-32 border-t border-border pt-6"
        >
          {watchlist()}
        </section>
        <section
          id="markets"
          className="mt-8 scroll-mt-20 lg:scroll-mt-32 border-t border-border pt-6"
        >
          {marketsSection()}
        </section>
        <div className="split mt-8 rule pb-3">
          <h2>On your desk</h2>
          <button
            className="link"
            onClick={() => {
              go("boards");
            }}
          >
            All dashboards <ArrowRight size={14} />
          </button>
        </div>
        <div className="wrap gap-6 mt-4">
          {[...boards]
            .sort((a, b) => Number(b.id === pin) - Number(a.id === pin))
            .map((b) => (
              <button
                className="link"
                key={b.id}
                onClick={() => {
                  go("dashboard", b.id);
                }}
              >
                {b.id === pin ? <Pin size={15} /> : <PanelsTopLeft size={15} />}
                {b.title}
              </button>
            ))}
        </div>
      </>
    );
  }

  function response(t: Turn, live: boolean) {
    const d = calc(t),
      m = t.metric,
      v = required(d.values[m]),
      g = required(d.growth[m]),
      prev = v / (1 + g / 100),
      diff = v - prev;
    const root = t.mode === "rca",
      forecast = t.mode === "forecast";
    const f = projection(d, m, live ? adjust : 0);
    const leader = d.states.find((s) => s.name === t.region);
    const subject = required(metrics[m]),
      market = t.region === "All India" ? "India" : t.region;
    const headline = root
      ? "Order volume explains 64% of the " +
        (diff < 0 ? "decline." : "increase.")
      : forecast
        ? display(f.total, m) +
          " in projected " +
          subject.toLowerCase() +
          (m === 3 ? "" : " over 90 days.")
        : subject +
          (g > 0 ? " grew " : " fell ") +
          Math.abs(g).toFixed(1) +
          "% to " +
          display(v, m) +
          ".";
    const summary = root
      ? market +
        " recorded " +
        display(v, m) +
        " in " +
        subject.toLowerCase() +
        " against " +
        display(prev, m) +
        " in the prior period. The model attributes " +
        display(Math.abs(diff) * 0.64, m) +
        " of this change to order volume."
      : forecast
        ? "At the current pace, " +
          market +
          " averages " +
          display(f.base, m) +
          " per 30 days. The projection rises from " +
          display(required(f.next[0]), m) +
          " in the first period to " +
          display(required(f.next[2]), m) +
          " in the third."
        : market +
          " recorded " +
          display(Math.abs(diff), m) +
          (diff > 0 ? " more" : " less") +
          " in " +
          subject.toLowerCase() +
          " than in the previous " +
          String(t.days) +
          " days. " +
          (leader
            ? market +
              " accounted for " +
              (
                (100 * v) /
                (m === 0
                  ? sum(d.states.map((x) => x.value))
                  : required(
                      report(t.days, t.end, "All India", t.product).values[m],
                    ))
              ).toFixed(1) +
              "% of national " +
              subject.toLowerCase() +
              "."
            : required(d.states[0]).name +
              " led sales with " +
              money(required(d.states[0]).value) +
              ", while Karnataka grew fastest at 31.2%.");
    const chart = (
      <ChartPicker key={t.q} t={t} pin={(kind) => attach("Trend", t, kind)} />
    );
    const caption = (label: string, kind: Kind) => (
      <div className="split mt-5 mb-2">
        <h3>{label}</h3>
        {attach(kind, t)}
      </div>
    );
    const table = (kind: Kind) => (
      <Sheet
        kind={kind}
        a={t}
        adjust={live ? adjust : 0}
        open={(s) => {
          period(t.days);
          category(t.product);
          openMarket(s);
        }}
      />
    );
    const markets = /state|market|across india|by region/i.test(t.q);
    return (
      <article className="min-w-0">
        <div className="row text-xs text-muted mb-4 flex-wrap">
          <span className="font-semibold text-text">{modes[t.mode]}</span> /{" "}
          {t.region} / {required(products[t.product])} / {date(t.end - t.days)}{" "}
          – {date(t.end - 1, true)}
        </div>
        <h1 className="display text-[clamp(29px,3vw,42px)]">{headline}</h1>
        <p className="copy mt-3">{summary}</p>
        {root ? (
          <>
            {chart}
            {caption("Driver breakdown", "Contributors")}
            {table("Contributors")}
            <div className="border-l-2 border-neutral-300 pl-5 my-5">
              <h3>What to check next</h3>
              <p className="copy mt-1">
                Discounts and returns contributed {price(diff * 0.47, m)}{" "}
                together. The product mix offset{" "}
                {display(Math.abs(diff) * 0.11, m)}. Check distributor reorder
                frequency before changing pricing.
              </p>
            </div>
            <p className="sub">
              Illustrative attribution. These estimates alone cannot establish
              cause.
            </p>
          </>
        ) : forecast ? (
          <>
            {caption("Scenario model", "Outlook")}
            <div className="grid md:grid-cols-[1fr_190px] items-center gap-5">
              <div className="min-w-0">
                <OutlookChart t={t} adjust={live ? adjust : 0} />
              </div>
              <div className="rounded-xl bg-subtle p-4">
                <div className="cap">Demand shift</div>
                <div className="num mt-2">{pct(live ? adjust : 0)}</div>
                {live && (
                  <input
                    className="w-full mt-4"
                    aria-label="Demand shift"
                    type="range"
                    value={adjust}
                    min="-20"
                    max="20"
                    onChange={(e) => {
                      tune(+e.target.value);
                    }}
                  />
                )}
                <div className="sub mt-3">Projected range</div>
                <b>
                  {display(f.total * 0.9, m)} – {display(f.total * 1.1, m)}
                </b>
                {live && (
                  <button
                    className="link mt-4 block"
                    onClick={() => {
                      tune(0);
                    }}
                  >
                    Reset scenario
                  </button>
                )}
              </div>
            </div>
            <h3 className="mt-6 mb-3">Period estimates</h3>
            {table("Outlook")}
          </>
        ) : (
          <>
            {chart}
            {caption("Period comparison", "Performance")}
            {table("Performance")}
            {markets && (
              <>
                {caption("Revenue by market", "Markets")}
                {table("Markets")}
              </>
            )}
            <details open={/channel/i.test(t.q)} className="my-5">
              <summary className="font-medium">Revenue by channel</summary>
              {caption("Daily composition", "Channels")}
              <Flow r={d} h={180} />
              <div className="wrap">
                {splitSeries(d.series).map((s, i) => (
                  <span className="row text-xs" key={i}>
                    <span
                      className="size-2 rounded-full"
                      style={{ background: required(colors[i]) }}
                    />
                    {required(channels[i])} {money(sum(s))}
                  </span>
                ))}
              </div>
            </details>
          </>
        )}
        <div className="split mt-5 pt-3 border-t border-border">
          <details className="sub flex-1">
            <summary>How this was calculated</summary>
            <p className="mt-2">
              Sample data for {t.days} complete days.{" "}
              {required(
                [
                  "Revenue sums net invoice values.",
                  "Orders count unique invoices.",
                  "Gross profit deducts cost of goods from sales.",
                  "Average order value divides sales by order count.",
                ][m],
              )}{" "}
              {forecast
                ? "The three periods assume 3%, 8.2% and 14% above the baseline, then apply the demand adjustment."
                : root
                  ? "Four preset weights divide the change between periods."
                  : "Changes compare equal periods."}
            </p>
          </details>
          <div className="row">
            <button
              title="Copy answer"
              className="icon"
              onClick={() => {
                void navigator.clipboard
                  .writeText(headline + " " + summary)
                  .then(
                    () => {
                      tell("Copied answer");
                    },
                    () => {
                      tell("Copy unavailable");
                    },
                  );
              }}
            >
              <Copy size={15} />
            </button>
            <button
              className="icon"
              title="Print answer"
              onClick={() => {
                window.print();
              }}
            >
              <Printer size={16} />
            </button>
            {attach("Metric", t)}
          </div>
        </div>
      </article>
    );
  }

  function marketsSection() {
    const current =
      national.states.find((s) => s.name === region) ??
      required(national.states[0]);
    const selected = report(days, now, current.name, product);
    return (
      <>
        <div className="split">
          <h2>Markets</h2>
          <div className="wrap">
            <Select
              label="Product"
              options={products}
              value={required(products[product])}
              set={(s) => {
                category(products.indexOf(s));
              }}
            />
            <span className="sub">Last {days} days</span>
          </div>
        </div>
        <div className="grid lg:grid-cols-[1.7fr_1fr] my-6 border-y border-border">
          <div className="min-w-0 py-6 lg:order-last lg:pl-8">
            <Select label="Market" options={names} value={region} set={area} />
            <div key={region} className="animate-rise">
              <div className="cap mt-7">Revenue · {days} days</div>
              <div className="row mt-1">
                <div className="num">{money(current.value)}</div>
                <Delta n={current.change} />
              </div>
              <Line r={selected} h={155} />
              {["Share of India sales", "Orders", "Gross margin"].map(
                (s, i) => (
                  <div className="split rule py-3" key={s}>
                    <span className="sub">{s}</span>
                    <b>
                      {required(
                        [
                          ((100 * current.value) / national.total).toFixed(2) +
                            "%",
                          fmt(current.orders),
                          current.margin.toFixed(1) + "%",
                        ][i],
                      )}
                    </b>
                  </div>
                ),
              )}
              <div className="wrap mt-5">
                <button
                  className="dark"
                  onClick={() => {
                    ask(
                      "What drove sales in " +
                        region +
                        " for " +
                        required(products[product]) +
                        " in the last " +
                        String(days) +
                        " days?",
                    );
                  }}
                >
                  Explain change <ArrowUpRight size={14} />
                </button>
                {attach("Trend", {
                  ...required(examples[0]),
                  region,
                  days,
                  product,
                })}
              </div>
            </div>
          </div>
          <div className="min-w-0 py-6">
            <h2 className="mb-4">Market rankings</h2>
            <Sheet
              kind="Markets"
              a={{ ...required(examples[0]), days, product, end: now }}
              open={(s) => {
                area(s);
                document.getElementById("markets")?.scrollIntoView();
              }}
            />
          </div>
        </div>
      </>
    );
  }
  function history(compact = false) {
    const results = threads.filter(
      (t) =>
        (compact || !tab || t.star) &&
        t.turns.some((z) => z.q.toLowerCase().includes(search.toLowerCase())),
    );
    return (
      <div className={compact ? "" : "max-w-4xl mx-auto"}>
        {!compact && (
          <div className="split mb-7">
            <h1>Conversations</h1>
            <button
              className="dark"
              onClick={() => {
                go("ask");
              }}
            >
              <Plus size={15} />
              New question
            </button>
          </div>
        )}
        <div className="split mb-7">
          <label className="field row flex-1">
            <Search size={15} />
            <input
              aria-label="Search conversations"
              autoFocus={compact}
              placeholder="Search any question"
              className="w-full"
              value={search}
              onChange={(e) => {
                find(e.target.value);
              }}
            />
          </label>
          {!compact && <Seg opts={["All", "Saved"]} value={tab} set={select} />}
        </div>
        {results.map((t, i) => {
          const z = required(t.turns.at(-1)),
            d = calc(z),
            when = new Date(t.at).toLocaleDateString("en-GB", {
              month: "short",
              day: "numeric",
            });
          return (
            <div
              key={t.id}
              className="rule py-4 row hover:bg-subtle animate-rise"
              style={{ animationDelay: String(i * 45) + "ms" }}
            >
              <button
                className="flex-1 min-w-0 row text-left gap-5"
                onClick={() => {
                  go(z.mode, t.id);
                }}
              >
                <div className="flex-1 min-w-0">
                  <div className="sub">
                    {when} · {t.turns.length}{" "}
                    {t.turns.length > 1 ? "questions" : "question"} ·{" "}
                    {modes[z.mode]}
                  </div>
                  <h3 className="mt-1 truncate">{required(t.turns[0]).q}</h3>
                  <div className="mt-2 sub truncate">
                    {z.region +
                      " · " +
                      required(metrics[z.metric]) +
                      " · " +
                      display(required(d.values[z.metric]), z.metric)}
                  </div>
                </div>
                {!compact && (
                  <div className="hidden sm:block w-32 pointer-events-none">
                    <Line r={d} small h={48} k={z.metric} />
                  </div>
                )}
              </button>
              <button
                className="icon"
                title="Save conversation"
                onClick={() => {
                  star(t);
                }}
              >
                <Bookmark size={16} fill={t.star ? "currentColor" : "none"} />
              </button>
            </div>
          );
        })}
        {!results.length && (
          <p className="sub py-6">No matching conversations.</p>
        )}
        {compact && (
          <button
            className="link mt-6"
            onClick={() => {
              go("history");
            }}
          >
            Open full history <ArrowRight size={16} />
          </button>
        )}
      </div>
    );
  }
  function shownRegion(t: Tile) {
    return filters.region === "Original markets" ? t.a.region : filters.region;
  }
  function shownChart(t: Tile) {
    return t.chart && allowedChart(t.chart, t.a.metric, shownRegion(t));
  }
  function visual(t: Tile) {
    const data = {
      ...t.a,
      end: now,
      region: shownRegion(t),
      product: filters.product < 0 ? t.a.product : filters.product,
      days: filters.days || t.a.days,
    };
    const d = calc(data),
      m = data.metric;
    return (
      <>
        <div className="sub mb-3">
          {data.region} · {required(products[data.product])} · {data.days}d
        </div>
        {t.kind === "Metric" ? (
          <div className="py-4">
            <div className="num">
              {display(required(d.values[m]), m)}{" "}
              <Delta n={required(d.growth[m])} />
            </div>
            <Line r={d} k={m} small h={90} />
          </div>
        ) : t.kind === "Trend" ? (
          <AnswerPlot r={d} k={m} kind={shownChart(t) ?? "Line"} />
        ) : t.kind === "Channels" ? (
          <>
            <Flow r={d} h={182} />
            <div className="wrap">
              {channels.map((c, i) => (
                <span key={c} className="row text-xs">
                  <span
                    className="size-2 rounded-full"
                    style={{ background: required(colors[i]) }}
                  />
                  {c}
                </span>
              ))}
            </div>
          </>
        ) : t.kind === "Contributors" ? (
          <Drivers r={d} k={m} />
        ) : t.kind === "Outlook" ? (
          <Fan r={d} k={m} adjust={t.adjust ?? 0} h={210} />
        ) : (
          <Sheet kind={t.kind} a={data} />
        )}
      </>
    );
  }
  function library() {
    return (
      <>
        <div className="split mb-7">
          <h1>Dashboards</h1>
          <button
            className="dark"
            onClick={() => {
              newBoard();
            }}
          >
            <Plus size={16} />
            Create dashboard
          </button>
        </div>
        <div className="grid md:grid-cols-2 gap-6">
          {[...boards]
            .sort((a, b) => Number(b.id === pin) - Number(a.id === pin))
            .map((b, i) => (
              <div
                key={b.id}
                className={
                  i === 0
                    ? "md:col-span-2 grid md:grid-cols-[1fr_1.6fr] items-center rounded-2xl bg-subtle p-6 gap-6"
                    : "border-t border-border pt-5 min-w-0"
                }
              >
                <div className="min-w-0">
                  <div className="split">
                    <div className="cap">
                      {b.id === pin ? "Pinned dashboard" : blockCount(b)}
                    </div>
                    <button
                      className="icon"
                      title="Pin dashboard"
                      onClick={() => {
                        pinIt(pin === b.id ? "" : b.id);
                      }}
                    >
                      <Pin
                        size={16}
                        fill={b.id === pin ? "currentColor" : "none"}
                      />
                    </button>
                  </div>
                  <button
                    className="display text-[32px] text-left my-2 wrap-anywhere"
                    onClick={() => {
                      go("dashboard", b.id);
                    }}
                  >
                    {b.title}
                  </button>
                  <p className="sub">
                    {blockCount(b)} · Edited {date(b.updated)}
                  </p>
                  <div className="row my-4">
                    <button
                      className="btn"
                      onClick={() => {
                        go("dashboard", b.id);
                      }}
                    >
                      Open <ArrowUpRight size={14} />
                    </button>
                    <button
                      className="link px-2"
                      onClick={() => {
                        go("build", b.id);
                      }}
                    >
                      Edit layout
                    </button>
                  </div>
                </div>
                <button
                  onClick={() => {
                    go("dashboard", b.id);
                  }}
                  className="grid grid-cols-2 gap-3 min-w-0 w-full paper p-3 rounded-xl"
                  aria-label={"Preview " + b.title}
                >
                  {b.tiles.slice(0, 2).map((t) => (
                    <div
                      key={t.id}
                      className="min-w-0 bg-white rounded-lg border border-border p-2 pointer-events-none"
                    >
                      <div className="cap text-left">{t.chart ?? t.kind}</div>
                      {t.kind === "Channels" ? (
                        <Flow h={110} r={calc(t.a)} bars />
                      ) : t.kind === "Outlook" ? (
                        <Fan h={110} r={calc(t.a)} />
                      ) : (
                        <Line small h={110} r={calc(t.a)} k={t.a.metric} />
                      )}
                    </div>
                  ))}
                  {!b.tiles.length && <span className="btn">Add blocks</span>}
                </button>
              </div>
            ))}
        </div>
      </>
    );
  }
  function dashboard(edit: boolean) {
    const items = board.tiles;
    function drop(t: Tile, i: number) {
      const old = items.findIndex((x) => x.id === t.id);
      if (old < 0) {
        const list = [...items];
        list.splice(i, 0, t);
        save({ ...board, tiles: list });
      } else
        save({
          ...board,
          tiles: reorder(items, old, Math.min(items.length - 1, i)),
        });
      hold(undefined);
    }
    function patch(x: Partial<typeof filters>) {
      scope({ ...filter, [board.id]: { ...filters, ...x } });
    }
    return (
      <>
        <button
          className="link mb-4"
          onClick={() => {
            go("boards");
          }}
        >
          <ChevronLeft size={14} />
          Dashboards
        </button>
        <div className="split mb-5">
          <div>
            <div className="cap mb-2">
              {edit
                ? "Studio · Saves automatically"
                : "Daily view · " + date(now)}
            </div>
            <h1 className="wrap-anywhere">{board.title}</h1>
          </div>
          <div className="wrap">
            {!edit && (
              <>
                <button
                  className="btn"
                  onClick={() => {
                    pinIt(pin === board.id ? "" : board.id);
                  }}
                >
                  <Pin size={14} />
                  {pin === board.id ? "Unpin" : "Pin"}
                </button>
                <button
                  className="btn"
                  onClick={() => {
                    land(landing === board.id ? "" : board.id);
                  }}
                >
                  <House size={14} />
                  {landing === board.id
                    ? "Reset start page"
                    : "Set as start page"}
                </button>
              </>
            )}
            <button
              className="dark"
              onClick={() => {
                go(edit ? "dashboard" : "build", board.id);
              }}
            >
              {edit ? "Done editing" : "Edit dashboard"}
              <ArrowRight size={14} />
            </button>
          </div>
        </div>
        {edit ? (
          <div className="wrap mb-4">
            <span className="sub">Drag or click to add</span>
            {types.map((kind) => (
              <button
                draggable
                key={kind}
                className="btn cursor-grab"
                onClick={() => {
                  add(board, tile(kind));
                }}
                onDragStart={(e) => {
                  e.dataTransfer.setData("text/plain", kind);
                  hold(tile(kind));
                }}
                onDragEnd={() => {
                  hold(undefined);
                }}
              >
                <Plus size={12} />
                {kind}
              </button>
            ))}
          </div>
        ) : (
          <div className="wrap mb-6">
            <Filter size={15} />
            <Select
              label="Market"
              options={["Original markets", "All India", ...names]}
              value={filters.region}
              set={(region) => {
                patch({ region });
              }}
            />
            <Select
              label="Period"
              options={["Original dates", "7 days", "30 days", "90 days"]}
              value={
                filters.days ? String(filters.days) + " days" : "Original dates"
              }
              set={(s) => {
                patch({ days: parseInt(s) || 0 });
              }}
            />
            <Select
              label="Product"
              options={["Original products", ...products]}
              value={products[filters.product] ?? "Original products"}
              set={(s) => {
                patch({ product: products.indexOf(s) });
              }}
            />
            <button
              className="link"
              onClick={() => {
                patch({ days: 0, region: "Original markets", product: -1 });
              }}
            >
              Reset
            </button>
          </div>
        )}
        <div
          className={
            "grid lg:grid-cols-2 gap-5 " + (edit ? "paper p-3 rounded-xl" : "")
          }
        >
          {items.map((t, i) => (
            <section
              key={t.id}
              onDragOver={(e) => {
                if (edit) e.preventDefault();
              }}
              onDrop={(e) => {
                e.preventDefault();
                if (edit && drag) drop(drag, i);
              }}
              className={
                "box animate-rise " +
                (t.wide ? "lg:col-span-2 " : "") +
                (drag && edit ? "hover:border-ink" : "")
              }
            >
              <div
                draggable={edit}
                onDragStart={(e) => {
                  e.dataTransfer.setData("text/plain", t.id);
                  hold(t);
                }}
                onDragEnd={() => {
                  hold(undefined);
                }}
                className={
                  "split " + (edit ? "cursor-grab rule mb-3 pb-2" : "")
                }
              >
                <h3 className="row">
                  {edit && <GripVertical size={17} />}
                  {["Trend", "Metric", "Outlook", "Contributors"].includes(
                    t.kind,
                  )
                    ? required(metrics[t.a.metric]) + " · "
                    : ""}
                  {shownChart(t) ?? t.kind}
                </h3>
                {edit && (
                  <div className="row gap-0">
                    <button
                      className="icon"
                      title="Move earlier"
                      disabled={!i}
                      onClick={() => {
                        drop(t, i - 1);
                      }}
                    >
                      <ArrowUp size={15} />
                    </button>
                    <button
                      className="icon"
                      title="Move later"
                      disabled={i === items.length - 1}
                      onClick={() => {
                        drop(t, i + 1);
                      }}
                    >
                      <ArrowDown size={15} />
                    </button>
                    <button
                      className="icon"
                      title="Resize block"
                      onClick={() => {
                        save({
                          ...board,
                          tiles: items.map((x) =>
                            t === x ? { ...x, wide: !x.wide } : x,
                          ),
                        });
                      }}
                    >
                      {t.wide ? (
                        <Minimize2 size={14} />
                      ) : (
                        <Maximize2 size={14} />
                      )}
                    </button>
                    <button
                      className="icon"
                      title="Remove block"
                      onClick={() => {
                        save({ ...board, tiles: items.filter((x) => x !== t) });
                      }}
                    >
                      <Trash2 size={14} />
                    </button>
                  </div>
                )}
              </div>
              {visual(t)}
            </section>
          ))}
          {edit && (
            <div
              className="lg:col-span-2 border border-dashed border-neutral-400 bg-white/70 py-9 text-center text-muted rounded-xl"
              onDragOver={(e) => {
                e.preventDefault();
              }}
              onDrop={(e) => {
                e.preventDefault();
                if (drag) drop(drag, items.length);
              }}
            >
              Drop a block here
            </div>
          )}
          {!items.length && !edit && (
            <button
              className="box"
              onClick={() => {
                go("build", board.id);
              }}
            >
              Add your first block
            </button>
          )}
        </div>
      </>
    );
  }
  function watchlist() {
    const val = (v: AlertRule) =>
      required(report(30, now, v.region).values[v.k]);
    const crossed = (v: AlertRule) =>
      v.enabled && (v.above ? val(v) > v.threshold : val(v) < v.threshold);
    const matches = alerts.filter(crossed);
    function configure(v: AlertRule) {
      editRule(v);
      pop("rule");
    }
    return (
      <div>
        <div className="split">
          <h2>Watchlist</h2>
          <button
            className="dark"
            onClick={() => {
              configure({ ...required(rules[0]), id: uuid() });
            }}
          >
            <Plus size={16} />
            New rule
          </button>
        </div>
        <div className="bg-subtle rounded-xl flex gap-4 items-center p-4 my-4">
          <span className="display text-3xl">{matches.length}</span>
          <div>
            <h2>
              {matches.length === 1
                ? "Metric outside its limit"
                : "Metrics outside their limits"}
            </h2>
            <p className="sub mt-1">
              Rolling 30 days · Sample data only · No notifications sent
            </p>
          </div>
        </div>
        {alerts.map((v) => {
          const actual = val(v),
            width = Math.max(actual, v.threshold) * 1.1;
          return (
            <div
              key={v.id}
              className="rule grid md:grid-cols-[1fr_1.3fr_auto] gap-6 py-6 items-center"
            >
              <div>
                <div className="row mb-2 cap">
                  <span
                    className={
                      "size-2 rounded-full " +
                      (!v.enabled
                        ? "bg-neutral-300"
                        : crossed(v)
                          ? "bg-err"
                          : "bg-ok")
                    }
                  />
                  {!v.enabled
                    ? "Paused"
                    : crossed(v)
                      ? "Triggered"
                      : "Within limit"}
                </div>
                <h3>
                  {required(metrics[v.k])} · {v.region}
                </h3>
                <div className="sub">
                  {v.above ? "Above " : "Below "}
                  {display(v.threshold, v.k)}
                </div>
              </div>
              <div>
                <div className="split mb-3">
                  <b>{display(actual, v.k)}</b>
                  <span className="sub">
                    {pct(100 * (actual / v.threshold - 1))} vs limit
                  </span>
                </div>
                <div className="relative rounded h-2 bg-subtle">
                  <div
                    key={width}
                    className={
                      "h-full origin-left animate-qa-fill rounded " +
                      (!v.enabled
                        ? "bg-neutral-300"
                        : crossed(v)
                          ? "bg-err"
                          : "bg-ok")
                    }
                    style={{ width: String((100 * actual) / width) + "%" }}
                  />
                  <div
                    style={{ left: String((100 * v.threshold) / width) + "%" }}
                    className="w-0.5 h-5 -top-1.5 bg-brand absolute"
                  />
                </div>
              </div>
              <div className="row">
                <button
                  className="link p-1"
                  onClick={() => {
                    configure(v);
                  }}
                >
                  Edit
                </button>
                <button
                  className="btn"
                  onClick={() => {
                    watch(
                      alerts.map((x) =>
                        x === v ? { ...x, enabled: !x.enabled } : x,
                      ),
                    );
                  }}
                >
                  {v.enabled ? "Pause" : "Resume"}
                </button>
                <button
                  className="btn"
                  onClick={() => {
                    ask(
                      "Explain " + required(metrics[v.k]) + " in " + v.region,
                    );
                  }}
                >
                  Investigate <ArrowUpRight size={13} />
                </button>
              </div>
            </div>
          );
        })}
      </div>
    );
  }
  function dialogs() {
    if (!modal) return null;
    const titleText: Record<string, string> = {
      evidence: "Evidence",
      rule: "Watch a metric",
      new: "Create dashboard",
      save: "Save to dashboard",
      screens: "Explore the workspace",
      history: "Conversations",
    };
    return (
      <div
        className={
          "fixed inset-0 bg-brand/25 z-50 flex " +
          (modal === "history" ? "" : "items-center justify-center p-4")
        }
        onMouseDown={(e) => {
          if (e.target === e.currentTarget) pop("");
        }}
      >
        <section
          role="dialog"
          aria-label={required(titleText[modal])}
          className={
            "bg-white overflow-auto shadow-xl w-full p-5 sm:p-7 animate-rise " +
            (modal === "history"
              ? "max-w-md h-full"
              : "rounded-2xl max-h-[88vh] " +
                (modal === "screens" || modal === "evidence"
                  ? "max-w-3xl"
                  : "max-w-md"))
          }
        >
          <div className="split mb-5">
            <h2>{required(titleText[modal])}</h2>
            <button
              className="icon"
              aria-label="Close"
              onClick={() => {
                pop("");
              }}
            >
              <X size={18} />
            </button>
          </div>
          {modal === "evidence" ? (
            <AnswerEvidence turns={thread.turns} />
          ) : modal === "history" ? (
            history(true)
          ) : modal === "screens" ? (
            <>
              <div className="grid sm:grid-cols-2 gap-3">
                {screens.map(({ page: p, title: name, Icon }) => (
                  <button
                    className="row hover:bg-subtle border border-border p-3 rounded-xl text-left"
                    key={p}
                    onClick={() => {
                      go(p);
                    }}
                  >
                    <Icon size={17} />
                    {name}
                    <ArrowUpRight className="ml-auto" size={15} />
                  </button>
                ))}
              </div>
              <CaseList
                open={(id) => {
                  location.assign(caseHash(id));
                  pop("");
                }}
              />
            </>
          ) : modal === "new" ? (
            <form
              className="space-y-4"
              onSubmit={(e) => {
                e.preventDefault();
                create();
              }}
            >
              <input
                className="field"
                placeholder="Dashboard name"
                aria-label="Dashboard name"
                autoFocus
                value={title}
                maxLength={50}
                onChange={(e) => {
                  name(e.target.value);
                }}
              />
              <button disabled={!title.trim()} className="dark">
                Create dashboard
              </button>
            </form>
          ) : modal === "save" && pending ? (
            <>
              <p className="sub">
                {pending.kind} · {pending.a.region} · {pending.a.days} days
              </p>
              {boards.map((b) => (
                <button
                  className="row w-full rule py-4 hover:bg-subtle"
                  key={b.id}
                  onClick={() => {
                    add(b, pending);
                  }}
                >
                  <LayoutDashboard size={15} />
                  {b.title}
                  <Plus size={15} className="ml-auto" />
                </button>
              ))}
              <button
                className="link mt-5"
                onClick={() => {
                  newBoard(pending);
                }}
              >
                <Plus size={15} />
                New dashboard
              </button>
            </>
          ) : modal === "rule" ? (
            <form
              className="flex flex-col gap-4"
              onSubmit={(e) => {
                e.preventDefault();
                watch([rule, ...alerts.filter((x) => x.id !== rule.id)]);
                pop("");
              }}
            >
              <Select
                label="Metric"
                value={required(metrics[rule.k])}
                options={metrics}
                set={(s) => {
                  editRule({ ...rule, k: metrics.indexOf(s) });
                }}
              />
              <Select
                label="Region"
                value={rule.region}
                options={["All India", ...names]}
                set={(region) => {
                  editRule({ ...rule, region });
                }}
              />
              <Select
                label="Direction"
                value={rule.above ? "Above" : "Below"}
                options={["Above", "Below"]}
                set={(s) => {
                  editRule({ ...rule, above: s === "Above" });
                }}
              />
              <label>
                Threshold{" "}
                {required(["(₹ lakh)", "(orders)", "(₹ lakh)", "(₹)"][rule.k])}
                <input
                  type="number"
                  min=".01"
                  step="any"
                  required
                  className="field mt-2"
                  value={rule.threshold || ""}
                  onChange={(e) => {
                    editRule({ ...rule, threshold: +e.target.value });
                  }}
                />
              </label>
              <div className="split">
                <button className="dark">Save rule</button>
                {alerts.some((x) => x.id === rule.id) && (
                  <button
                    type="button"
                    className="link"
                    onClick={() => {
                      watch(alerts.filter((x) => x.id !== rule.id));
                      pop("");
                    }}
                  >
                    Delete rule
                  </button>
                )}
              </div>
            </form>
          ) : null}
        </section>
      </div>
    );
  }
  const latest = useRef<HTMLDivElement>(null);
  const busy = page === "working";
  const activeThread = answering || busy ? thread.id : "";
  const turnCount = thread.turns.length;
  useLayoutEffect(() => {
    if (activeThread)
      latest.current?.scrollIntoView({ block: "start", behavior: "instant" });
  }, [activeThread, turnCount]);
  useLayoutEffect(() => {
    if (page === "markets" || page === "alerts")
      document
        .getElementById(page === "markets" ? "markets" : "watchlist")
        ?.scrollIntoView();
  }, [page]);
  function chatRail() {
    return (
      <nav
        aria-label="Chat history"
        className="hidden lg:block sticky top-36 self-start max-h-[calc(100dvh-160px)] overflow-auto pr-5 border-r border-border"
      >
        <div className="split mb-3">
          <h3>History</h3>
          <button
            className="icon"
            title="Find conversation"
            onClick={() => {
              pop("history");
            }}
          >
            <Search size={16} />
          </button>
        </div>
        {threads.map((t) => (
          <button
            className={
              "mb-1 flex w-full items-start gap-2 rounded-xl px-3 py-3 text-left text-[13px] leading-5 hover:bg-subtle " +
              (activeThread === t.id
                ? "bg-brand-soft text-brand"
                : "text-muted")
            }
            key={t.id}
            aria-current={activeThread === t.id ? "page" : undefined}
            onClick={() => {
              if (activeThread !== t.id)
                go(required(t.turns.at(-1)).mode, t.id);
            }}
          >
            {t.star ? (
              <Bookmark size={15} className="mt-0.5" />
            ) : (
              <MessagesSquare size={15} className="mt-0.5" />
            )}
            <span className="line-clamp-2 wrap-anywhere">
              {required(t.turns[0]).q}
            </span>
          </button>
        ))}
        <button
          className="link mt-4"
          onClick={() => {
            go("history");
          }}
        >
          All conversations <ArrowRight size={14} />
        </button>
      </nav>
    );
  }
  function conversation() {
    const follow = [
      a.mode === "rca" ? "Show the trend" : "What drove this change?",
      a.mode === "forecast" ? "Show actuals" : "Project the next 90 days",
      a.region === "All India" ? "And Maharashtra?" : "And all India?",
      a.days === 7 ? "Same for 30 days" : "Same for last week",
    ];
    const phases = [
      "Reading your question",
      "Matching records",
      a.mode === "forecast"
        ? "Projecting demand"
        : a.mode === "rca"
          ? "Comparing drivers"
          : "Comparing periods",
      "Checking totals",
    ];
    return (
      <div
        role="region"
        aria-label="Chat transcript"
        className="mx-auto max-w-[850px] [overflow-anchor:none]"
      >
        <div className="min-w-0">
          {thread.turns.map((t, i) => {
            const last = i === thread.turns.length - 1;
            return (
              <div
                key={thread.id + String(i)}
                ref={last ? latest : null}
                id={"turn-" + String(i)}
                className={
                  "scroll-mt-36 pb-7 " +
                  (last ? "min-h-[calc(100dvh-126px)]" : "")
                }
              >
                <div className="mb-5 flex justify-end">
                  <div className="max-w-[88%] rounded-2xl rounded-tr-sm bg-brand-soft px-4 py-3 text-[15px] leading-6 whitespace-pre-wrap wrap-anywhere text-text">
                    {t.q}
                  </div>
                </div>
                <div className="flex items-start gap-3">
                  <div className="hidden size-8 shrink-0 place-items-center rounded-xl bg-brand text-white sm:grid">
                    <Layers size={17} />
                  </div>
                  <div className="min-w-0 flex-1">
                    {last && busy ? (
                      <section
                        role="status"
                        className="rounded-2xl border border-border bg-white p-5"
                      >
                        <div className="split">
                          <strong>{required(phases[step])}</strong>
                          <span className="sub">
                            {modes[t.mode]} · {step + 1} / 4
                          </span>
                        </div>
                        <div className="my-4 grid grid-cols-4 gap-1">
                          {phases.map((x, j) => (
                            <div
                              key={x}
                              className={
                                "h-1 rounded " +
                                (j <= step ? "bg-brand" : "bg-subtle")
                              }
                            />
                          ))}
                        </div>
                        <div className="h-[190px] overflow-auto">
                          {step === 0 ? (
                            <div className="wrap">
                              {[
                                required(metrics[k]),
                                t.region,
                                required(products[t.product]),
                                String(t.days) + " days",
                              ].map((x, j) => (
                                <span
                                  key={x}
                                  className="animate-rise rounded-md bg-subtle px-3 py-2"
                                  style={{
                                    animationDelay: String(j * 100) + "ms",
                                  }}
                                >
                                  {x}
                                </span>
                              ))}
                            </div>
                          ) : step === 1 ? (
                            <div>
                              {r.labels.slice(-4).map((d, j) => (
                                <div
                                  className="split rule animate-rise py-2"
                                  style={{
                                    animationDelay: String(j * 130) + "ms",
                                  }}
                                  key={d}
                                >
                                  {d}
                                  <b>
                                    {display(
                                      required(r.lines[k]).slice(-4)[j] ?? 0,
                                      k,
                                    )}
                                  </b>
                                </div>
                              ))}
                            </div>
                          ) : step === 2 ? (
                            t.mode === "forecast" ? (
                              <Fan r={r} k={k} h={170} />
                            ) : t.mode === "rca" ? (
                              <Drivers r={r} k={k} h={170} />
                            ) : (
                              <Line r={r} k={k} h={170} />
                            )
                          ) : (
                            <div className="row">
                              <Check size={17} />
                              {required(metrics[k])} ·{" "}
                              {display(r.values[k] ?? 0, k)} · {t.region}
                            </div>
                          )}
                        </div>
                        <button
                          className="link mt-4"
                          onClick={() => {
                            go(t.mode, thread.id);
                          }}
                        >
                          Show answer <ArrowRight size={14} />
                        </button>
                      </section>
                    ) : (
                      response(t, last)
                    )}
                  </div>
                </div>
              </div>
            );
          })}
          {!busy && (
            <div className="wrap">
              {follow.map((q) => (
                <button
                  key={q}
                  className="btn rounded-full text-xs"
                  onClick={() => {
                    ask(q, true);
                  }}
                >
                  {q}
                  <ArrowUpRight size={13} />
                </button>
              ))}
            </div>
          )}
          <div className="sticky bottom-0 z-30 min-h-[115px] bg-gradient-to-t from-page from-75% pt-4 pb-4">
            {busy ? (
              <div className="row rounded-xl border border-border bg-white p-4 text-muted">
                <Activity className="animate-pulse" size={16} />
                Preparing your answer…
              </div>
            ) : (
              composer(true)
            )}
          </div>
        </div>
      </div>
    );
  }
  function askPage() {
    return (
      <div className="mx-auto max-w-[820px] pt-[6vh]">
        <div className="mb-7">
          <span className="cap">Sales workspace · India</span>
          <h1 className="mt-3">What would you like to know?</h1>
        </div>
        {composer()}
        <div className="split mt-3 sub">
          <span>Question type detected automatically</span>
          <span>Sample data through {date(now - 1)}</span>
        </div>
        <div className="mt-9 grid gap-3 sm:grid-cols-3">
          {examples.map((v, i) => (
            <button
              key={v.mode}
              className="box group flex flex-col text-left hover:border-brand"
              onClick={() => {
                ask(v.q);
              }}
            >
              <span className="split w-full">
                <span className="cap">{modes[v.mode]}</span>
                <ArrowUpRight size={16} />
              </span>
              <span className="my-3 text-[15px] font-medium leading-6">
                {v.q}
              </span>
              <span className="pointer-events-none mt-auto block w-full">
                {i === 1 ? (
                  <div className="space-y-2 py-2">
                    {portions.map((n) => (
                      <span
                        key={n}
                        className="block h-2 origin-left animate-qa-fill rounded-sm bg-brand"
                        style={{
                          width: String(Math.abs(n) * 140) + "%",
                          opacity: n < 0 ? 0.4 : 0.8,
                        }}
                      />
                    ))}
                  </div>
                ) : (
                  <Line r={calc(v)} small h={57} k={i} />
                )}
              </span>
            </button>
          ))}
        </div>
      </div>
    );
  }
  return (
    <div className="qa-workspace min-h-screen bg-page">
      <header className="border-b border-border bg-white lg:sticky lg:top-0 z-40">
        <div className="mx-auto flex max-w-[1500px] flex-wrap items-center gap-3 px-4 py-3 lg:px-8">
          <button
            className="row text-xl font-semibold tracking-tight"
            onClick={() => {
              go("ask");
            }}
          >
            <Layers className="text-brand" size={24} />
            Cephei
          </button>
          <nav className="order-last flex w-full gap-1 overflow-x-auto md:order-none md:ml-5 md:w-auto">
            {tabs.map(({ page: p, label, Icon, covers }) => (
              <button
                key={p}
                className={
                  "row shrink-0 rounded-lg px-3 py-2 text-[13px] font-medium hover:bg-subtle " +
                  (caseId === null && (page === p || covers.includes(page))
                    ? "bg-brand-soft text-brand"
                    : "text-muted")
                }
                onClick={() => {
                  go(p);
                }}
              >
                <Icon size={15} />
                {label}
              </button>
            ))}
          </nav>
          <Link className="link ml-auto" to="/onboarding/ready?stage=published">
            Onboarding <ArrowUpRight size={14} />
          </Link>
        </div>
      </header>
      <main className="mx-auto max-w-[1460px] px-4 sm:px-7 lg:px-10">
        <div className="split mb-4 py-3 sticky top-0 lg:top-[59px] z-30 bg-page">
          <div className="row sub">
            <button
              className="icon"
              title="Conversation drawer"
              onClick={() => {
                pop("history");
              }}
            >
              <PanelLeft size={17} />
            </button>
            Sample data · Preview
          </div>
          <div className="wrap">
            {(answering || busy) && (
              <>
                <button
                  className="icon"
                  title="Save conversation"
                  onClick={() => {
                    star(thread);
                  }}
                >
                  <Bookmark
                    size={16}
                    fill={thread.star ? "currentColor" : "none"}
                  />
                </button>
                <button
                  className="btn"
                  onClick={() => {
                    go("ask");
                  }}
                >
                  <Plus size={15} />
                  New chat
                </button>
                {answering && (
                  <button
                    className="btn"
                    onClick={() => {
                      pop("evidence");
                    }}
                  >
                    <FileText size={15} />
                    Evidence
                  </button>
                )}
              </>
            )}
            <button
              className="btn"
              aria-label="Explore"
              onClick={() => {
                pop("screens");
              }}
            >
              <Grid2X2 size={14} />
              <span className="hidden sm:inline">Explore</span>
            </button>
          </div>
        </div>
        <div className="pb-6">
          {caseId !== null ? (
            <CaseScreen key={caseId} id={caseId} />
          ) : page === "home" || page === "markets" || page === "alerts" ? (
            home()
          ) : page === "ask" || busy || answering ? (
            <div className="mx-auto grid max-w-[1240px] grid-cols-1 lg:grid-cols-[245px_minmax(0,1fr)] lg:gap-10">
              {chatRail()}
              <div className="min-w-0">
                {page === "ask" ? askPage() : conversation()}
              </div>
            </div>
          ) : page === "history" ? (
            history()
          ) : page === "boards" ? (
            library()
          ) : (
            dashboard(page === "build")
          )}
        </div>
      </main>
      {drag && answering && (
        <div className="fixed right-4 bottom-6 z-50 rounded-2xl border border-brand bg-white p-4 shadow-lg">
          <h3>Drop onto a dashboard</h3>
          {boards.map((b) => (
            <button
              key={b.id}
              className="btn my-2 block w-full"
              onDragOver={(e) => {
                e.preventDefault();
              }}
              onDrop={(e) => {
                e.preventDefault();
                add(b, drag);
              }}
            >
              {b.title}
            </button>
          ))}
        </div>
      )}
      {dialogs()}
      {toast && (
        <div
          role="status"
          className="dark fixed bottom-8 left-1/2 z-50 -translate-x-1/2"
        >
          {toast}
        </div>
      )}
    </div>
  );
}
