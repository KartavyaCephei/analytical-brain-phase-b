/** Made-up watch rules (step 16). */
import type { HttpHandler } from "msw";
import type { WatchProps } from "../features/questions/watch/HomeWatch";

const rule = { area: "sales", above: false, enabled: true };

export const watch: Pick<WatchProps, "rules" | "options" | "check"> = {
  rules: [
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
      scope_label: "All regions",
      above: true,
      limit: 4000,
      limit_text: "4,000",
      unit_label: "orders",
    },
  ],
  options: {
    measures: [
      { area: "sales", measure: "net_sales", label: "Net sales", unit_label: "EUR" },
      { area: "sales", measure: "orders", label: "Orders", unit_label: "orders" },
    ],
    scope_label: "Region",
    scopes: ["North", "South", "East", "West"].map((label) => ({ value: label.toLowerCase(), label })),
  },
  check: {
    period_text: "Last 30 complete days",
    outside_count: 1,
    rules: [
      { rule_id: "r-1", state: "triggered", value_text: "€89,000", difference_text: "−€6,000", value_position: 0.85, limit_position: 0.91 },
      { rule_id: "r-2", state: "within", value_text: "3,240", difference_text: "−760", value_position: 0.74, limit_position: 0.91 },
    ],
  },
};

export const watchHandlers: HttpHandler[] = [];
