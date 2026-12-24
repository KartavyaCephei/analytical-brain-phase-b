/** Helpers for made-up replies of the server. Only for mocks and tests: here numbers are formatted, in the app never. */
import type { Schemas } from "../api/client";

export type Card = Schemas["AnswerCard"];
export type Reply = Schemas["TurnResponse"];
type Visual = Schemas["VisualSpec"];
type Data = Schemas["VisualData"];
type Tone = "better" | "worse" | "neutral";
export type Row = [name: string, value: number | null];

export const num = (n: number) => n.toLocaleString("en-GB");
export const euro = (n: number) => "€" + num(n);
export const total = (rows: Row[]) => rows.reduce((s, r) => s + (r[1] ?? 0), 0);
export const change = (now: number, before: number) => {
  const p = (100 * (now - before)) / before;
  return (p > 0 ? "+" : p < 0 ? "−" : "") + Math.abs(p).toFixed(1) + "%";
};

type Format = (n: number) => string;
export function rowsData(names: string[], rows: Row[], format: Format = euro, unknown = "Unknown"): Data {
  const [first = "Name", second = "Value"] = names;
  return {
    columns: ["d.name", "m.value"],
    column_labels: { "d.name": first, "m.value": second },
    rows: rows.map(([n, v]) => [n, v]),
    text: rows.map(([n, v]) => [n, v === null ? unknown : format(v)]),
    truncated: false,
  };
}

export function visual(kind: Visual["kind"], title: string, data: Data, more: Partial<Visual> = {}): Visual {
  return { kind, title, subtitle: "", measure: "m.value", run_ids: ["r1"], priority: 1, data, ...more };
}
export const bars = (title: string, rows: Row[], format: Format = euro, first = "Region") =>
  visual("bar_h", title, rowsData([first, title], rows, format), { dimension: "d.name" });

/** A trend with "nice" ticks as the server sends them. */
export function trend(title: string, rows: Row[], ticks: number[], format: Format = euro, more: Partial<Visual> = {}): Visual {
  return visual("line", title, rowsData(["Month", title], rows, format), {
    axis_ticks: { value: ticks.map((value) => ({ value, text: format(value) })) },
    ...more,
  });
}

export function kpi(title: string, text: string, value: number | null, more: Partial<Visual> = {}, tone: Tone | null = null): Visual {
  return visual("kpi_card", title, { columns: ["m.value"], rows: [[value]], text: [[text]], tone: [[tone]] }, more);
}

export function table(title: string, data: Data, more: Partial<Schemas["TableSpec"]> = {}): Schemas["TableSpec"] {
  return { run_id: "r1", title, columns: data.columns, truncated: false, grand_total: null, data, ...more };
}

const how: Schemas["HowMade"] = {
  compare_mode: null,
  data_as_of: {},
  date_ranges: ["1–30 November 2026"],
  definitions: { "disclosure:row_limit": "internal" },
  engine: "mock",
  filters_applied: [],
  freshness_gap: null,
  grain_rollup: null,
  missing_key_policy: null,
  model_version: 1,
  null_handling: [],
  rank_mode: null,
  rls_applied: true,
  share_scope: null,
  stale: false,
  sql: ["SELECT region, SUM(net_amount) AS net_sales\nFROM sales\nWHERE sold_on >= DATE '2026-11-01' AND sold_on < DATE '2026-12-01'\nGROUP BY region"],
};

let count = 0;
export function card(part: Partial<Card> = {}): Card {
  const id = "sq_" + String(++count);
  return {
    sub_question_id: id,
    question_span: "",
    route: "data",
    status: "ok",
    narrative: null,
    narrative_notice: null,
    how_made: part.status && part.status !== "ok" && part.status !== "partial" ? null : how,
    verdict_target_id: id,
    ...part,
  };
}

export function reply(answers: Card[], part: Partial<Reply> = {}): Reply {
  const id = "T-" + String(4800 + ++count);
  return {
    turn_id: id,
    trace_id: id,
    answers,
    turn_summary: null,
    metrics: {
      cache_hits: 0,
      cost_usd: null,
      latency_ms: 0,
      llm_calls: 0,
      per_step_ms: {},
      tokens_in: null,
      tokens_out: null,
      tool_calls: 0,
      warehouse_statements: 0,
    },
    ...part,
  };
}
