// Mock handlers for the rule and metric builders: GET /model/datasets, /catalog/columns/{id}/values,
// /rules, /rules/preview, /metrics and /metrics/preview (B3.5, B3.6). Spread into `handlers`.
//
// Previews are counted from the generated rows in builderData.ts, the way the backend's rule
// and metric compilers count them, so changing a value changes the numbers.
import { delay, http, HttpResponse, type RequestHandler } from "msw";
import type { Schemas } from "../api/client";
import {
  BUILDER_DATASETS,
  datasetRows,
  findColumn,
  findField,
  maskValue,
  MOCK_TODAY,
  NON_ADDITIVE_TOTAL,
  PREVIEW_MONTHS,
  type Cell,
  type Row,
} from "./builderData";
import { errorBody } from "./data";
import { MOCK_METRICS, MOCK_RULES } from "./modelData";

const API = "*/api";
const MAX_PAGE = 500;

type Json = Record<string, unknown>;

function isRecord(value: unknown): value is Json {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function str(value: unknown): string | null {
  return typeof value === "string" ? value : null;
}

function invalid(message: string, code = "validation_error") {
  return HttpResponse.json(errorBody(code, message), { status: 422 });
}

/** A refused metric: "not_additive" for a total of a percentage (exact spec text), else "invalid_metric". */
function invalidMetric(reason: string) {
  return reason === NON_ADDITIVE_TOTAL
    ? invalid(reason, "not_additive")
    : invalid(`This metric can't be used: ${reason}.`, "invalid_metric");
}

/* Rules and metrics saved while the mocks run (the Screen 5 lists stay as they are). */
const savedRules = new Map<string, Schemas["ModelRule"]>();
const savedMetrics = new Map<string, Schemas["ModelMetric"]>();
let seq = 0;

function newId(prefix: string): string {
  seq += 1;
  return `${prefix}-0000-4000-8000-${String(seq).padStart(12, "0")}`;
}

/* ------------------------------------------------------------------ rule evaluation */

type Condition = { field_id: string; op: string; value: unknown; agg: string | null };
type Group = { mode: "all" | "any"; items: (Condition | Group)[] };
type Ast = {
  dataset_id: string;
  per: string | null;
  entity_field_id: string | null;
  date_field_id: string | null;
  where: Group;
};

function parseGroup(value: unknown, depth: number): Group | string {
  if (!isRecord(value)) return "a group must be an object";
  const all = value.all;
  const any = value.any;
  if (Array.isArray(all) === Array.isArray(any)) return "a group has exactly one of 'all' or 'any'";
  const list = (Array.isArray(all) ? all : any) as unknown[];
  if (list.length === 0) return "a group needs at least one condition";
  if (depth > 2) return "at most 2 levels of ALL/ANY groups";
  const items: (Condition | Group)[] = [];
  for (const item of list) {
    if (isRecord(item) && ("all" in item || "any" in item)) {
      const group = parseGroup(item, depth + 1);
      if (typeof group === "string") return group;
      items.push(group);
      continue;
    }
    if (!isRecord(item) || str(item.field_id) === null || str(item.op) === null) return "a condition needs a column and an operator";
    items.push({ field_id: String(item.field_id), op: String(item.op), value: item.value ?? null, agg: str(item.agg) });
  }
  return { mode: Array.isArray(all) ? "all" : "any", items };
}

function parseAst(value: unknown): Ast | string {
  if (!isRecord(value) || value.version !== 1) return "the rule must be a version 1 business rule";
  const dataset = str(value.dataset_id);
  if (dataset === null) return "the rule needs a table";
  const where = parseGroup(value.where, 1);
  if (typeof where === "string") return where;
  const ast: Ast = {
    dataset_id: dataset,
    per: str(value.per),
    entity_field_id: str(value.entity_field_id),
    date_field_id: str(value.date_field_id),
    where,
  };
  const topAggs = where.items.some((i) => "op" in i && i.agg !== null);
  if (topAggs && where.mode !== "all") return "number of / total of conditions belong in the top ALL group";
  if (topAggs && ast.entity_field_id === null) return "number of / total of conditions need an entity (per what?)";
  if (ast.per !== null && ast.date_field_id === null) return "'per' needs a date field";
  return ast;
}

function asNumber(value: unknown): number {
  return typeof value === "number" ? value : Number(value);
}

function compare(cell: Cell, op: string, value: unknown): boolean {
  if (op === "is_empty") return cell === null || cell === "";
  if (cell === null) return op === "ne" || op === "not_in";
  const numeric = typeof cell === "number";
  const norm = (v: unknown): string | number => (numeric ? asNumber(v) : String(v));
  const c: string | number = typeof cell === "boolean" ? String(cell) : cell;
  switch (op) {
    case "eq":
      return c === norm(value);
    case "ne":
      return c !== norm(value);
    case "in":
      return Array.isArray(value) && value.map(norm).includes(c);
    case "not_in":
      return Array.isArray(value) && !value.map(norm).includes(c);
    case "contains":
      return String(c).toLowerCase().includes(String(value).toLowerCase());
    case "gt":
    case "after":
      return c > norm(value);
    case "ge":
      return c >= norm(value);
    case "lt":
    case "before":
      return c < norm(value);
    case "le":
      return c <= norm(value);
    case "between":
      return Array.isArray(value) && c >= norm(value[0]) && c <= norm(value[1]);
    case "in_last_days": {
      const since = new Date(Date.parse(MOCK_TODAY) - asNumber(value) * 86_400_000).toISOString().slice(0, 10);
      return String(c) >= since;
    }
    default:
      return false;
  }
}

/** Row-level test, skipping "number of / total of" conditions (as the rule compiler does). */
function rowMatches(row: Row, group: Group): boolean {
  const tests = group.items.filter((i) => !("op" in i) || i.agg === null);
  if (tests.length === 0) return true;
  const one = (i: Condition | Group) => ("op" in i ? compare(row[i.field_id] ?? null, i.op, i.value) : rowMatches(row, i));
  return group.mode === "all" ? tests.every(one) : tests.some(one);
}

const LATEST_MONTH = PREVIEW_MONTHS[PREVIEW_MONTHS.length - 1] ?? "2026-11";

function previewRule(ast: Ast): { matching: number; total: number } {
  let rows = datasetRows(ast.dataset_id);
  // With a period, the preview counts the latest complete month.
  if (ast.per !== null && ast.date_field_id !== null) {
    const date = ast.date_field_id;
    rows = rows.filter((r) => String(r[date] ?? "").startsWith(LATEST_MONTH));
  }
  if (ast.entity_field_id === null) {
    return { total: rows.length, matching: rows.filter((r) => rowMatches(r, ast.where)).length };
  }
  const entity = ast.entity_field_id;
  const groups = new Map<string, Row[]>();
  for (const row of rows) {
    const key = String(row[entity] ?? "");
    groups.set(key, [...(groups.get(key) ?? []), row]);
  }
  const aggs = ast.where.items.filter((i): i is Condition => "op" in i && i.agg !== null);
  let matching = 0;
  for (const members of groups.values()) {
    const ok = members.filter((r) => rowMatches(r, ast.where));
    const pass =
      aggs.length === 0
        ? ok.length > 0
        : aggs.every((a) => {
            const values = ok.map((r) => r[a.field_id] ?? null).filter((v) => v !== null);
            const total = values.reduce<number>((s, v) => s + asNumber(v), 0);
            const n = a.agg === "count" ? values.length : a.agg === "sum" ? total : values.length ? total / values.length : 0;
            return compare(n, a.op, a.value);
          });
    if (pass) matching += 1;
  }
  return { total: groups.size, matching };
}

function allRules(): Schemas["ModelRule"][] {
  const byId = new Map(MOCK_RULES.map((r) => [r.id, r]));
  for (const [id, rule] of savedRules) byId.set(id, rule);
  return [...byId.values()];
}

function allMetrics(): Schemas["ModelMetric"][] {
  const byId = new Map(MOCK_METRICS.map((m) => [m.id, m]));
  for (const [id, metric] of savedMetrics) byId.set(id, metric);
  return [...byId.values()];
}

function nameTaken(name: string, taken: readonly string[]): boolean {
  const wanted = name.trim().toLowerCase();
  return taken.some((t) => t.trim().toLowerCase() === wanted);
}

const PER_SCOPE: Record<string, Schemas["TimeScope"]> = { month: "per_month", quarter: "per_quarter", year: "per_year" };

/** Check a rule body like the API; the parsed rule, or an error response. */
function readRule(body: unknown) {
  if (!isRecord(body)) return invalid("The rule is missing.", "invalid_rule");
  const ast = parseAst(body.condition);
  if (typeof ast === "string") return invalid(`This rule can't be used: ${ast}.`, "invalid_rule");
  if (ast.dataset_id !== body.dataset_id) return invalid("The rule's table does not match.", "invalid_rule");
  const dataset = BUILDER_DATASETS.find((d) => d.id === ast.dataset_id);
  if (dataset === undefined) return invalid("This table is not part of your data.", "unknown_field");
  const known = new Set(dataset.fields.map((f) => f.id));
  const ids = [ast.entity_field_id, ast.date_field_id].filter((i): i is string => i !== null);
  const walk = (g: Group): void => {
    for (const i of g.items) {
      if ("op" in i) ids.push(i.field_id);
      else walk(i);
    }
  };
  walk(ast.where);
  if (ids.some((i) => !known.has(i))) return invalid("A column in this rule is not part of its table.", "unknown_field");
  return { body, ast, dataset };
}

function ruleFrom(id: string, body: Json, ast: Ast): Schemas["ModelRule"] {
  const { matching, total } = previewRule(ast);
  const ruleType = str(body.rule_type) ?? "exclusion";
  return {
    id,
    review_state: "confirmed",
    card_id: null,
    confidence: null,
    name: String(body.name).trim(),
    description: str(body.description) ?? "",
    rule_type: ruleType as Schemas["RuleType"],
    dataset_id: ast.dataset_id,
    time_scope: ast.per === null ? "none" : (PER_SCOPE[ast.per] ?? "none"),
    condition: body.condition as Schemas["ModelRule"]["condition"],
    output: isRecord(body.output) ? body.output : null,
    used_by_metrics: allMetrics().filter((m) => m.rule_ids.includes(id)).length,
    effect_pct: total === 0 ? null : Math.round((1000 * matching) / total) / 10,
  };
}

async function saveRule(request: Request, id: string | null) {
  await delay();
  const read = readRule(await request.json());
  if (read instanceof Response) return read;
  const { body, ast } = read;
  const name = str(body.name)?.trim() ?? "";
  if (name === "") return invalid("Give the rule a name.", "invalid_rule");
  if (id !== null && !allRules().some((r) => r.id === id)) {
    return HttpResponse.json(errorBody("rule_not_found", "This rule no longer exists."), { status: 404 });
  }
  const others = allRules().filter((r) => r.id !== id).map((r) => r.name);
  if (nameTaken(name, others)) {
    return HttpResponse.json(errorBody("name_taken", "A rule with this name already exists."), { status: 409 });
  }
  const rule = ruleFrom(id ?? newId("a11e0099"), body, ast);
  savedRules.set(rule.id, rule);
  return HttpResponse.json(rule, { status: id === null ? 201 : 200 });
}

/* ------------------------------------------------------------------ metric evaluation */

type Simple = { dataset_id: string; field_id: string; agg: string; rule_ids: string[]; date_field_id: string };

function parseSimple(value: unknown): Simple | string {
  if (!isRecord(value) || value.version !== 1 || value.kind !== "simple") return "a simple metric is expected";
  const dataset = str(value.dataset_id);
  const fieldId = str(value.field_id);
  const agg = str(value.agg);
  const date = str(value.date_field_id);
  if (dataset === null || fieldId === null || agg === null || date === null) return "table, column, calculation and date are needed";
  const ruleIds = Array.isArray(value.rule_ids) ? value.rule_ids.map(String) : [];
  const f = findField(fieldId);
  if (f === null) return "the column is not part of your data";
  if (agg === "sum" && f.additivity === "non_additive") return NON_ADDITIVE_TOTAL;
  if ((agg === "sum" || agg === "avg") && f.builder_type !== "number") return "only numbers can be totalled or averaged";
  return { dataset_id: dataset, field_id: fieldId, agg, rule_ids: ruleIds, date_field_id: date };
}

function exclusions(ruleIds: readonly string[]): Group[] {
  return allRules()
    .filter((r) => ruleIds.includes(r.id))
    .map((r) => parseAst(r.condition))
    .filter((a): a is Ast => typeof a !== "string")
    .map((a) => a.where);
}

function monthly(m: Simple): (number | null)[] {
  const excluded = exclusions(m.rule_ids);
  const rows = datasetRows(m.dataset_id).filter((r) => !excluded.some((g) => rowMatches(r, g)));
  return PREVIEW_MONTHS.map((month) => {
    const cells = rows
      .filter((r) => String(r[m.date_field_id] ?? "").startsWith(month))
      .map((r) => r[m.field_id] ?? null)
      .filter((v): v is string | number | boolean => v !== null);
    const numbers = cells.map(asNumber).filter(Number.isFinite);
    switch (m.agg) {
      case "count":
        return cells.length;
      case "count_distinct":
        return new Set(cells.map(String)).size;
      case "sum":
        return numbers.reduce((s, v) => s + v, 0);
      case "avg":
        return numbers.length === 0 ? null : numbers.reduce((s, v) => s + v, 0) / numbers.length;
      case "min":
        return numbers.length === 0 ? null : Math.min(...numbers);
      case "max":
        return numbers.length === 0 ? null : Math.max(...numbers);
      default:
        return null;
    }
  });
}

type MetricRead = { values: (number | null)[]; unit: string | null } | string;

function evaluateMetric(expression: unknown): MetricRead {
  if (!isRecord(expression)) return "the metric is missing";
  const unit = str(expression.unit);
  if (expression.kind === "ratio") {
    const top = parseSimple(expression.numerator);
    const bottom = parseSimple(expression.denominator);
    if (typeof top === "string") return top;
    if (typeof bottom === "string") return bottom;
    const a = monthly(top);
    const b = monthly(bottom);
    const scale = unit === "%" ? 100 : 1;
    return {
      unit,
      values: a.map((v, i) => {
        const d = b[i] ?? null;
        return v === null || d === null || d === 0 ? null : (scale * v) / d;
      }),
    };
  }
  const simple = parseSimple(expression);
  return typeof simple === "string" ? simple : { unit, values: monthly(simple) };
}

function periodValue(month: string, value: number | null): Schemas["PeriodValue"] {
  return { period: `${month}-01`, value: value === null ? null : value.toFixed(2) };
}

function preview(read: { values: (number | null)[]; unit: string | null }): Schemas["MetricPreview"] {
  const trend = PREVIEW_MONTHS.map((month, i) => periodValue(month, read.values[i] ?? null));
  return { latest: trend[trend.length - 1] ?? periodValue(LATEST_MONTH, null), trend, unit: read.unit };
}

async function saveMetric(request: Request, id: string | null) {
  await delay();
  const body: unknown = await request.json();
  if (!isRecord(body)) return invalid("The metric is missing.", "invalid_metric");
  const read = evaluateMetric(body.expression);
  if (typeof read === "string") return invalidMetric(read);
  const name = str(body.name)?.trim() ?? "";
  if (name === "") return invalid("Give the metric a name.", "invalid_metric");
  if (id !== null && !allMetrics().some((m) => m.id === id)) {
    return HttpResponse.json(errorBody("metric_not_found", "This metric no longer exists."), { status: 404 });
  }
  const others = allMetrics()
    .filter((m) => m.id !== id)
    .flatMap((m) => [m.name, m.display_name ?? m.name]);
  if (nameTaken(name, others)) {
    return HttpResponse.json(errorBody("name_taken", "A metric with this name already exists."), { status: 409 });
  }
  const shown = preview(read);
  const direction = str(body.desired_direction);
  const metric: Schemas["ModelMetric"] = {
    id: id ?? newId("3e7c0099"),
    review_state: "confirmed",
    card_id: null,
    confidence: null,
    name,
    display_name: name,
    description: str(body.description),
    metric_type: body.metric_type === "ratio" ? "ratio" : "simple",
    expression: body.expression as Schemas["ModelMetric"]["expression"],
    unit: str(body.unit),
    desired_direction: direction === null ? null : (direction as Schemas["Direction"]),
    additivity: body.metric_type === "ratio" ? "non_additive" : "additive",
    rule_ids: Array.isArray(body.rule_ids) ? body.rule_ids.map(String) : [],
    latest: shown.latest,
    trend: shown.trend,
  };
  savedMetrics.set(metric.id, metric);
  return HttpResponse.json(metric, { status: id === null ? 201 : 200 });
}

/** Forget what was saved (tests). */
export function resetBuilderMocks(): void {
  savedRules.clear();
  savedMetrics.clear();
}

export const builderHandlers: RequestHandler[] = [
  http.get(`${API}/model/datasets`, async ({ request }) => {
    await delay();
    const url = new URL(request.url);
    const offset = Number(url.searchParams.get("offset") ?? "0");
    const limit = Number(url.searchParams.get("limit") ?? "100");
    if (!Number.isInteger(offset) || offset < 0 || !Number.isInteger(limit) || limit < 1 || limit > MAX_PAGE) {
      return invalid("offset or limit is not valid.");
    }
    return HttpResponse.json({
      total: BUILDER_DATASETS.length,
      offset,
      limit,
      items: BUILDER_DATASETS.slice(offset, offset + limit),
    });
  }),

  http.get(`${API}/catalog/columns/:id/values`, async ({ params, request }) => {
    await delay();
    const found = findColumn(String(params.id));
    if (found === null) return HttpResponse.json(errorBody("not_found", "This column was not found."), { status: 404 });
    const url = new URL(request.url);
    const q = (url.searchParams.get("q") ?? "").toLowerCase();
    const offset = Number(url.searchParams.get("offset") ?? "0");
    const limit = Number(url.searchParams.get("limit") ?? "50");
    const masked = found.field.personal_data;
    const counts = new Map<string | null, number>();
    for (const row of datasetRows(found.dataset.id)) {
      const cell = row[found.field.id] ?? null;
      const text = cell === null ? null : String(cell);
      const key = text === null ? null : masked ? maskValue(text) : text;
      counts.set(key, (counts.get(key) ?? 0) + 1);
    }
    const items = [...counts.entries()]
      .map(([value, count]) => ({ value, count }))
      .filter((v) => q === "" || (v.value ?? "").toLowerCase().includes(q))
      .sort((a, b) => b.count - a.count || String(a.value).localeCompare(String(b.value)));
    return HttpResponse.json({
      total: items.length,
      offset,
      limit,
      column_id: String(params.id),
      masked,
      items: items.slice(offset, offset + limit),
    });
  }),

  http.post(`${API}/rules/preview`, async ({ request }) => {
    await delay();
    const read = readRule(await request.json());
    if (read instanceof Response) return read;
    const { matching, total } = previewRule(read.ast);
    const affected = MOCK_METRICS.filter((m) => isRecord(m.expression) && m.expression.dataset_id === read.ast.dataset_id).map((m) => m.id);
    const result: Schemas["RulePreview"] = {
      matching,
      total,
      pct: total === 0 ? 0 : Math.round((1000 * matching) / total) / 10,
      affected_metric_ids: affected,
    };
    return HttpResponse.json(result);
  }),
  http.post(`${API}/rules`, ({ request }) => saveRule(request, null)),
  http.put(`${API}/rules/:id`, ({ params, request }) => saveRule(request, String(params.id))),

  http.post(`${API}/metrics/preview`, async ({ request }) => {
    await delay();
    const body: unknown = await request.json();
    if (!isRecord(body)) return invalid("The metric is missing.", "invalid_metric");
    const read = evaluateMetric(body.expression);
    if (typeof read === "string") return invalidMetric(read);
    return HttpResponse.json(preview(read));
  }),
  http.post(`${API}/metrics`, ({ request }) => saveMetric(request, null)),
  http.put(`${API}/metrics/:id`, ({ params, request }) => saveMetric(request, String(params.id))),
];
