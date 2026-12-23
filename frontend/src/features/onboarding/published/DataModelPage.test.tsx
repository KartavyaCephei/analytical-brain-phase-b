import { screen, within } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";
import type { Schemas } from "../../../api/client";
import { resetMockState } from "../../../mocks/handlers";
import { server } from "../../../mocks/server";
import { renderApp } from "../../../test/render";

const T1 = "00000000-0000-0000-0000-000000000101";
const T2 = "00000000-0000-0000-0000-000000000102";

function pageOf<T>(items: T[]) {
  return { total: items.length, offset: 0, limit: 500, items };
}

const base = { card_id: null, confidence: null } as const;

const datasets: Schemas["ModelDataset"][] = [
  { id: T1, name: "Orders", technical_name: "t_ord", description: "One row per customer order.", grain: null, fields: [] },
  { id: T2, name: "Customers", technical_name: "t_cus", description: "Who buys from you.", grain: null, fields: [] },
];

const metrics = [
  { ...base, id: "m1", review_state: "confirmed", name: "net_sales", display_name: "Net sales", description: "Sales after returns.",
    metric_type: "simple", expression: {}, unit: "USD", desired_direction: null, additivity: null, rule_ids: [], latest: null, trend: [] },
  { ...base, id: "m2", review_state: "rejected", name: "dropped", display_name: "Dropped metric", description: null,
    metric_type: "simple", expression: {}, unit: null, desired_direction: null, additivity: null, rule_ids: [], latest: null, trend: [] },
];

const rules = [
  { ...base, id: "r1", review_state: "auto_approved", name: "Valid orders", description: "Cancelled orders do not count.",
    rule_type: "filter", dataset_id: T1, time_scope: null, condition: {}, output: null, used_by_metrics: 1, effect_pct: null },
];

const joins = [
  { ...base, id: "j1", review_state: "confirmed", from_dataset_id: T1, from_name: "Orders", to_dataset_id: T2,
    to_name: "Customers", description: "Each order belongs to one customer.", cardinality: null, match_pct: null, from_columns: [], to_columns: [], from_field_id: null, to_field_id: null, join_type: "left", fan_out_risk: false },
];

describe("Your data model page", () => {
  it("lists the published model in plain words, outside the onboarding steps", async () => {
    resetMockState({ stage: "published" });
    server.use(
      http.get("*/api/model/datasets", () => HttpResponse.json(pageOf(datasets))),
      http.get("*/api/model/metrics", () => HttpResponse.json(pageOf(metrics))),
      http.get("*/api/model/rules", () => HttpResponse.json(pageOf(rules))),
      http.get("*/api/model/joins", () => HttpResponse.json(pageOf(joins))),
    );

    renderApp("/model");

    expect(await screen.findByRole("heading", { level: 1, name: "Your data model" })).toBeInTheDocument();
    expect(screen.queryByText(/Step \d of 7/)).not.toBeInTheDocument();

    const tables = await screen.findByRole("list", { name: "Tables" });
    expect(within(tables).getByText("Orders")).toBeInTheDocument();
    expect(within(tables).getByText("One row per customer order.")).toBeInTheDocument();

    const numbers = await screen.findByRole("list", { name: "Metrics" });
    expect(within(numbers).getByText("Net sales")).toBeInTheDocument();
    expect(within(numbers).getByText("Sales after returns.")).toBeInTheDocument();
    expect(within(numbers).queryByText("Dropped metric")).not.toBeInTheDocument();

    const ruleList = await screen.findByRole("list", { name: "Business rules" });
    expect(within(ruleList).getByText("Cancelled orders do not count.")).toBeInTheDocument();
    expect(await within(ruleList).findByText("Applies to Orders")).toBeInTheDocument();

    const links = await screen.findByRole("list", { name: "Connections" });
    expect(within(links).getByText("Orders → Customers")).toBeInTheDocument();

    expect(screen.getByRole("link", { name: /Back to your insights/ })).toHaveAttribute("href", "/onboarding/ready");
  });
});

it("searches every section with one box and says how many match", async () => {
  resetMockState({ stage: "published" });
  server.use(
    http.get("*/api/model/datasets", () => HttpResponse.json(pageOf(datasets))),
    http.get("*/api/model/metrics", () => HttpResponse.json(pageOf(metrics))),
    http.get("*/api/model/rules", () => HttpResponse.json(pageOf(rules))),
    http.get("*/api/model/joins", () => HttpResponse.json(pageOf(joins))),
  );
  const { user } = renderApp("/model");

  const tables = await screen.findByRole("list", { name: "Tables" });
  await within(tables).findByText("Orders");
  await user.type(screen.getByRole("searchbox", { name: "Search your data model" }), "who buys");
  expect(within(tables).getByText("Customers")).toBeInTheDocument();
  expect(within(tables).queryByText("Orders")).not.toBeInTheDocument();
  expect(screen.getByText("1 of 5")).toBeInTheDocument();
});
