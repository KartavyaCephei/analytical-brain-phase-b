/** Made-up watch rules (step 16). */
import type { Schemas } from "../api/client";
import { http, HttpResponse, type HttpHandler } from "msw";

type Rule = Schemas["WatchRule"];
type RuleBody = Schemas["WatchRuleBody"];
type RuleCheck = Schemas["WatchResult"];
type RuleOptions = Schemas["WatchOptions"];
type WatchCheck = Schemas["WatchCheck"];

const rule = { area: "sales", above: false, enabled: true };

const rules: Rule[] = [
  {
    ...rule,
    rule_id: "r-1",
    measure: "net_sales",
    measure_label: "Net sales",
    scope_value: "east",
    scope_label: "East",
    limit: 95000,
    limit_text: "€95,000",
    unit_label: "EUR",
  },
  {
    ...rule,
    rule_id: "r-2",
    measure: "orders",
    measure_label: "Orders",
    scope_value: null,
    scope_label: "All regions",
    above: true,
    limit: 4000,
    limit_text: "4,000",
    unit_label: "orders",
  },
  // The user may no longer see this one.
  {
    rule_id: "r-3",
    area: null,
    measure: null,
    measure_label: null,
    scope_value: null,
    scope_label: null,
    above: true,
    limit: null,
    limit_text: null,
    unit_label: null,
    enabled: true,
  },
];

const options: RuleOptions = {
  measures: [
    { area: "sales", measure: "net_sales", label: "Net sales", unit_label: "EUR" },
    { area: "sales", measure: "orders", label: "Orders", unit_label: "orders" },
    { area: "service", measure: "late_share", label: "Late deliveries", unit_label: "%" },
  ],
  areas: [
    { area: "sales", scope_label: "Region", scopes: ["North", "South", "East", "West"].map((label) => ({ value: label.toLowerCase(), label })) },
    { area: "service", scope_label: null, scopes: [] },
  ],
};

const results: RuleCheck[] = [
  { rule_id: "r-1", state: "triggered", value_text: "€89,000", difference_text: "−€6,000", value_position: 0.85, limit_position: 0.91 },
  { rule_id: "r-2", state: "within", value_text: "3,240", difference_text: "−760", value_position: 0.74, limit_position: 0.91 },
  { rule_id: "r-3", state: "unavailable" },
];

export const watch: { rules: Rule[]; options: RuleOptions; check: WatchCheck } = {
  rules,
  options,
  check: { period_text: "Last 30 complete days", outside_count: 1, rules: results },
};

let kept = [...rules];
let made = 0;
export function forgetWatch() {
  kept = [...rules];
  made = 0;
}

function toRule(rule_id: string, body: RuleBody): Rule {
  const measure = options.measures.find((m) => m.area === body.area && m.measure === body.measure);
  const area = options.areas.find((a) => a.area === body.area);
  const unit = measure?.unit_label ?? "";
  return {
    ...body,
    rule_id,
    scope_value: body.scope_value ?? null,
    measure_label: measure?.label ?? body.measure,
    scope_label: area?.scopes.find((s) => s.value === body.scope_value)?.label ?? (area?.scope_label ? "All regions" : null),
    limit_text: String(body.limit) + " " + unit,
    unit_label: unit,
  };
}
const missing = () => HttpResponse.json({ detail: "not_found" }, { status: 404 });

export const watchHandlers: HttpHandler[] = [
  http.get("/api/watch-rules", () => HttpResponse.json({ rules: kept, options })),
  http.post("/api/watch-rules/check", () => {
    const checked = kept.map((r): RuleCheck => {
      if (!r.enabled) return { rule_id: r.rule_id, state: "paused" };
      return results.find((x) => x.rule_id === r.rule_id) ?? { rule_id: r.rule_id, state: "no_data", message: "No data in this period." };
    });
    const outside_count = checked.filter((r) => r.state === "triggered").length;
    return HttpResponse.json({ period_text: watch.check.period_text, outside_count, rules: checked });
  }),
  http.post("/api/watch-rules", async ({ request }) => {
    made += 1;
    const added = toRule("r-new-" + String(made), (await request.json()) as RuleBody);
    kept = [...kept, added];
    return HttpResponse.json(added, { status: 201 });
  }),
  http.put("/api/watch-rules/:id", async ({ params, request }) => {
    const old = kept.find((r) => r.rule_id === params.id);
    if (!old) return missing();
    const changed = toRule(old.rule_id, (await request.json()) as RuleBody);
    kept = kept.map((r) => (r === old ? changed : r));
    return HttpResponse.json(changed);
  }),
  http.delete("/api/watch-rules/:id", ({ params }) => {
    if (!kept.some((r) => r.rule_id === params.id)) return missing();
    kept = kept.filter((r) => r.rule_id !== params.id);
    return new HttpResponse(null, { status: 204 });
  }),
];
