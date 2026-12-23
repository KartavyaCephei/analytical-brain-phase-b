import { choose } from "../../../../test/choose";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { afterAll, afterEach, beforeAll, describe, expect, it, vi } from "vitest";
import { BUILDER_FIELD, NON_ADDITIVE_TOTAL } from "../../../../mocks/builderData";
import { resetBuilderMocks } from "../../../../mocks/builderHandlers";
import { errorBody } from "../../../../mocks/data";
import { DATASET, METRIC_IDS, MOCK_METRICS, RULE_IDS } from "../../../../mocks/modelData";
import { server } from "../../../../mocks/server";
import { MetricBuilder } from "./MetricBuilder";

beforeAll(() => {
  // jsdom has no layout: the trend chart measures its box.
  vi.stubGlobal(
    "ResizeObserver",
    class {
      observe() {}
      unobserve() {}
      disconnect() {}
    },
  );
});

afterAll(() => {
  vi.unstubAllGlobals();
});

afterEach(() => {
  resetBuilderMocks();
});

const SLOW = { timeout: 3000 };
const HOW = ["Count", "Count distinct", "Total", "Average", "Min", "Max"];

function renderMetric(metricId?: string) {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  const onClose = vi.fn();
  const onSaved = vi.fn();
  const user = userEvent.setup();
  render(
    <QueryClientProvider client={queryClient}>
      <MetricBuilder {...(metricId === undefined ? {} : { metricId })} onClose={onClose} onSaved={onSaved} />
    </QueryClientProvider>,
  );
  return { user, onClose, onSaved };
}

function capture(method: string, path: RegExp) {
  const bodies: unknown[] = [];
  server.events.on("request:start", ({ request }) => {
    if (request.method === method && path.test(new URL(request.url).pathname)) {
      void request.clone().json().then((b: unknown) => bodies.push(b));
    }
  });
  return bodies;
}

async function ready() {
  return screen.findByRole("combobox", { name: "Table" }, SLOW);
}

function how(name: string) {
  return within(screen.getByRole("group", { name: "How" })).getByRole("button", { name });
}

async function pickColumn(user: ReturnType<typeof userEvent.setup>, table: string, column: string) {
  await choose(user, screen.getByRole("combobox", { name: "Table" }), table);
  await choose(user, screen.getByRole("combobox", { name: "Column" }), column);
}

describe("MetricBuilder", () => {
  it("shows the six steps and a preview side by side, in plain words", async () => {
    renderMetric();
    await ready();
    const dialog = screen.getByRole("dialog", { name: "Create a metric" });
    const steps = within(dialog).getAllByRole("heading", { level: 3 }).map((h) => h.textContent);
    expect(steps).toEqual([
      "1. Name",
      "2. What do you want to measure?",
      "3. Which records?",
      "4. Which date?",
      "5. Unit and format",
      "6. Is higher better?",
    ]);
    expect(within(dialog).getByRole("region", { name: "Preview" })).toBeInTheDocument();
    expect(within(screen.getByRole("group", { name: "How" })).getAllByRole("button").map((b) => b.textContent)).toEqual(HOW);
    expect(dialog).not.toHaveTextContent(/\b(SQL|aggregation|filter|predicate)\b/i);
  });

  it("disables Total on a percentage with the exact reason, on hover, focus and next to the column", async () => {
    const { user } = renderMetric();
    await ready();
    await pickColumn(user, "Sales Orders", "Discount %");
    const total = how("Total");
    expect(total).toHaveAttribute("aria-disabled", "true");
    expect(total).toHaveAccessibleDescription(NON_ADDITIVE_TOTAL);
    expect(screen.getAllByText(NON_ADDITIVE_TOTAL).length).toBeGreaterThan(0);
    await user.click(total);
    expect(total).toHaveAttribute("aria-pressed", "false");
    expect(how("Average")).not.toHaveAttribute("aria-disabled");
  });

  it("disables Total, Average, Min and Max on a text ID column, saying why", async () => {
    const { user } = renderMetric();
    await ready();
    await pickColumn(user, "Sales Orders", "Order ID");
    expect(how("Total")).toHaveAccessibleDescription("Only numbers can be totalled. This column holds text.");
    expect(how("Average")).toHaveAttribute("aria-disabled", "true");
    expect(how("Min")).toHaveAccessibleDescription(/numbers or dates/);
    expect(how("Count distinct")).not.toHaveAttribute("aria-disabled");
  });

  it("previews the latest complete month and a 6-month trend; rules change the number", async () => {
    const { user } = renderMetric();
    await ready();
    await pickColumn(user, "Sales Orders", "Net Amount");
    await user.click(how("Total"));
    expect(screen.getByRole("combobox", { name: "Which date?" })).toHaveDisplayValue("Order Date");
    const preview = screen.getByRole("region", { name: "Preview" });
    expect(await within(preview).findByText("Nov 2026", {}, SLOW)).toBeInTheDocument();
    const value = within(preview).getByTestId("preview-value");
    const before = value.textContent;
    expect(within(preview).getByText(/in Jun 2026, .* in Nov 2026\.$/)).toBeInTheDocument();

    const rules = screen.getByRole("combobox", { name: "Which records?" });
    await user.click(rules);
    await user.click(await screen.findByRole("option", { name: /Exclude cancelled orders/ }, SLOW));
    await waitFor(() => {
      expect(within(preview).getByTestId("preview-value").textContent).not.toBe(before);
    }, SLOW);
  });

  it("only offers rules that decide which records count, and says why others can't be used", async () => {
    const { user } = renderMetric();
    await ready();
    await pickColumn(user, "Tertiary Scans", "Scan Code");
    await user.click(screen.getByRole("combobox", { name: "Which records?" }));
    expect(await screen.findByRole("option", { name: /Exclude junk scans/ }, SLOW)).not.toHaveAttribute("aria-disabled");
    const active = screen.getByRole("option", { name: /Active retailer/ });
    expect(active).toHaveAttribute("aria-disabled", "true");
    expect(active).toHaveTextContent(/decide which records count/);
    expect(screen.queryByRole("option", { name: /Exclude cancelled orders/ })).not.toBeInTheDocument();
  });

  it("saves a new metric as a C5 definition", async () => {
    const { user, onSaved } = renderMetric();
    const bodies = capture("POST", /\/metrics$/);
    await ready();
    await user.type(screen.getByRole("textbox", { name: /Metric name/ }), "Net sales");
    await pickColumn(user, "Sales Orders", "Net Amount");
    await user.click(how("Total"));
    await user.click(screen.getByRole("combobox", { name: "Which records?" }));
    await user.click(await screen.findByRole("option", { name: /Exclude cancelled orders/ }, SLOW));
    await user.type(screen.getByRole("combobox", { name: "Unit" }), "₹");
    await user.click(screen.getByRole("radio", { name: "No" }));
    await user.click(screen.getByRole("button", { name: "Save metric" }));
    await waitFor(() => {
      expect(onSaved).toHaveBeenCalledWith(expect.objectContaining({ name: "Net sales", review_state: "confirmed" }));
    }, SLOW);
    const definition = {
      version: 1,
      kind: "simple",
      dataset_id: DATASET.salesOrders.id,
      field_id: BUILDER_FIELD.netAmount,
      agg: "sum",
      rule_ids: [RULE_IDS.cancelledOrders],
      date_field_id: BUILDER_FIELD.orderDate,
      unit: "₹",
      format: "number",
      desired_direction: "decrease",
    };
    expect(bodies[0]).toEqual({
      name: "Net sales",
      description: null,
      metric_type: "simple",
      expression: definition,
      rule_ids: [RULE_IDS.cancelledOrders],
      time_field_id: BUILDER_FIELD.orderDate,
      unit: "₹",
      format: { style: "number" },
      desired_direction: "decrease",
    });
  });

  it("divides one metric by another", async () => {
    const { user, onSaved } = renderMetric();
    const bodies = capture("POST", /\/metrics$/);
    await ready();
    await user.type(screen.getByRole("textbox", { name: /Metric name/ }), "Average order value");
    await user.click(screen.getByRole("radio", { name: "Divide one metric by another" }));
    await choose(user, await screen.findByRole("combobox", { name: "Metric to divide" }, SLOW), "Primary Sales Value");
    await choose(user, screen.getByRole("combobox", { name: "Divide by" }), "Confirmed Orders");
    expect(within(screen.getByRole("combobox", { name: "Divide by" })).queryByRole("option", { name: "Achievement %" })).toBeNull();
    const preview = screen.getByRole("region", { name: "Preview" });
    expect(await within(preview).findByText("Nov 2026", {}, SLOW)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Save metric" }));
    await waitFor(() => {
      expect(onSaved).toHaveBeenCalled();
    }, SLOW);
    const sales = MOCK_METRICS.find((m) => m.id === METRIC_IDS.salesValue)?.expression;
    const orders = MOCK_METRICS.find((m) => m.id === METRIC_IDS.confirmedOrders)?.expression;
    expect(bodies[0]).toMatchObject({
      metric_type: "ratio",
      expression: { version: 1, kind: "ratio", numerator: sales, denominator: orders },
      time_field_id: null,
      rule_ids: [],
    });
  });

  it("opens an existing metric and saves the edit with PUT", async () => {
    const { user, onSaved } = renderMetric(METRIC_IDS.tertiaryVolume);
    const bodies = capture("PUT", /\/metrics\//);
    await ready();
    expect(screen.getByRole("dialog", { name: "Edit metric" })).toBeInTheDocument();
    expect(screen.getByRole("textbox", { name: /Metric name/ })).toHaveValue("Tertiary Volume");
    expect(screen.getByRole("combobox", { name: "Table" })).toHaveDisplayValue("Tertiary Scans");
    expect(screen.getByRole("combobox", { name: "Column" })).toHaveDisplayValue("Scan Code");
    expect(how("Count distinct")).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByRole("button", { name: "Remove Exclude junk scans" })).toBeInTheDocument();
    expect(screen.getByRole("combobox", { name: "Which date?" })).toHaveDisplayValue("Scan Date");
    await user.click(screen.getByRole("radio", { name: "Neither" }));
    await user.click(screen.getByRole("button", { name: "Save metric" }));
    await waitFor(() => {
      expect(onSaved).toHaveBeenCalledWith(expect.objectContaining({ id: METRIC_IDS.tertiaryVolume }));
    }, SLOW);
    expect(bodies[0]).toMatchObject({ name: "Tertiary Volume", desired_direction: "neutral", expression: { agg: "count_distinct" } });
  });

  it("validates before saving", async () => {
    const { user, onSaved } = renderMetric();
    await ready();
    await user.click(screen.getByRole("button", { name: "Save metric" }));
    expect(screen.getByRole("textbox", { name: /Metric name/ })).toHaveAccessibleDescription("Enter a name for this metric.");
    expect(screen.getByRole("combobox", { name: "Table" })).toHaveAccessibleDescription("Choose a table.");
    expect(onSaved).not.toHaveBeenCalled();
  });

  it("explains a taken name (409) and a refused metric (422)", async () => {
    const { user } = renderMetric();
    await ready();
    await user.type(screen.getByRole("textbox", { name: /Metric name/ }), "Tertiary Volume");
    await pickColumn(user, "Tertiary Scans", "Coils");
    await user.click(how("Total"));
    await user.click(screen.getByRole("button", { name: "Save metric" }));
    await waitFor(() => {
      expect(screen.getByRole("textbox", { name: /Metric name/ })).toHaveAccessibleDescription(
        "A metric with this name already exists. Choose another name.",
      );
    }, SLOW);

    server.use(
      http.post("*/api/metrics", () => HttpResponse.json(errorBody("validation_error", NON_ADDITIVE_TOTAL), { status: 422 })),
    );
    await user.clear(screen.getByRole("textbox", { name: /Metric name/ }));
    await user.type(screen.getByRole("textbox", { name: /Metric name/ }), "Coils total");
    await user.click(screen.getByRole("button", { name: "Save metric" }));
    const alert = await screen.findByRole("alert", {}, SLOW);
    expect(alert).toHaveTextContent("We couldn't save this metric.");
    expect(alert).toHaveTextContent(NON_ADDITIVE_TOTAL);
  });

  it("asks before discarding changes", async () => {
    const { user, onClose } = renderMetric();
    await ready();
    await user.type(screen.getByRole("textbox", { name: /Metric name/ }), "Draft");
    await user.keyboard("{Escape}");
    await user.click(within(screen.getByRole("alertdialog", { name: "Discard changes?" })).getByRole("button", { name: "Discard changes" }));
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("works with the keyboard: a How option is chosen with Enter", async () => {
    const { user } = renderMetric();
    await ready();
    await pickColumn(user, "Tertiary Scans", "Coils");
    how("Count").focus();
    await user.tab();
    expect(how("Count distinct")).toHaveFocus();
    await user.keyboard("{Enter}");
    expect(how("Count distinct")).toHaveAttribute("aria-pressed", "true");
  });
});
