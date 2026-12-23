import { screen, waitFor, within } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { describe, expect, it, vi } from "vitest";
import type { Schemas } from "../../../api/client";
import { server } from "../../../mocks/server";
import { RcaSheetPanel } from "./RcaSheetPanel";
import { renderWithModel } from "./rcaTestUtils";

vi.mock("echarts-for-react/lib/core", () => ({ default: () => <div data-testid="echart" /> }));

const METRIC = "00000000-0000-0000-0000-000000000100";
const ZONE = "00000000-0000-0000-0000-000000000501";
const STATE = "00000000-0000-0000-0000-000000000502";
const PHONE = "00000000-0000-0000-0000-000000000503";
const DEALER = "00000000-0000-0000-0000-000000000504";

function sheet(extra: Partial<Schemas["RcaSheet"]> = {}): Schemas["RcaSheet"] {
  return {
    metric_id: METRIC,
    name: "sales",
    display_name: "Sales",
    status: "proposed",
    sheet_state: "needs_you",
    entity: { field_id: DEALER, name: "Dealer code", table: "Dealers" },
    entity_reason: "Each row is one dealer's invoice",
    entity_confirmed: false,
    entity_options: [{ field_id: DEALER, name: "Dealer code", table: "Dealers" }],
    allowed_cuts: [
      { field_id: ZONE, name: "Zone", selected: true, via_relationship_id: null, via_table: null, hierarchy_id: null, hierarchy_name: "Geography", level: 1 },
      { field_id: STATE, name: "State", selected: true, via_relationship_id: null, via_table: "Dealers", hierarchy_id: null, hierarchy_name: null, level: null },
    ],
    blocked_cuts: [{ field_id: PHONE, name: "Phone", reason: "personal data" }],
    cuts_confirmed: false,
    cuts_checked: true,
    formula: { driver_id: "f", chain: "Sales = Invoices × Avg invoice value", parts: ["Invoices", "Avg invoice value"], status: "proposed" },
    additivity: { current: "non_additive", expected: "additive", mismatch: true },
    noise: 0.06,
    noise_months: 24,
    season: { seasonal: true, strength: 0.4, peak_months: [10, 11], low_months: [6], years: 3 },
    drivers: [
      { driver_id: "d1", field_id: ZONE, name: "Zone", strength: 0.7, status: "proposed" },
      { driver_id: "d2", field_id: STATE, name: "State", strength: 0.3, status: "proposed" },
    ],
    ...extra,
  };
}

function serve(initial: Schemas["RcaSheet"]) {
  const patches: unknown[] = [];
  let approved = 0;
  server.use(
    http.get("*/api/model/metrics/:id/rca-sheet", () => HttpResponse.json(initial)),
    http.patch("*/api/model/metrics/:id/rca-sheet", async ({ request }) => {
      const body = (await request.json()) as Schemas["RcaSheetUpdate"];
      patches.push(body);
      const ids = new Set(body.allowed_field_ids ?? []);
      return HttpResponse.json(
        sheet({ allowed_cuts: initial.allowed_cuts.map((c) => ({ ...c, selected: ids.has(c.field_id) })), cuts_confirmed: true }),
      );
    }),
    http.post("*/api/model/metrics/:id/rca-sheet/approve", () => {
      approved += 1;
      return HttpResponse.json(sheet({ sheet_state: "confirmed" }));
    }),
  );
  return { patches, approvedCount: () => approved };
}

describe("RcaSheetPanel", () => {
  it("shows every part of the sheet", async () => {
    serve(sheet());
    renderWithModel(<RcaSheetPanel metricId={METRIC} />);
    expect(await screen.findByText("How to explain Sales")).toBeInTheDocument();
    expect(screen.getByRole("combobox", { name: "Who Sales is about" })).toHaveAttribute("data-value", DEALER);
    expect(screen.getByText("Sales = Invoices × Avg invoice value")).toBeInTheDocument();
    expect(screen.getByText(/Normal change ±6% a month/)).toBeInTheDocument();
    expect(screen.getByText("Seasonal")).toBeInTheDocument();
    expect(screen.getByText(/Usually high in Oct, Nov/)).toBeInTheDocument();
    expect(screen.getByTestId("echart")).toBeInTheDocument();
    expect(screen.getByRole("note")).toHaveTextContent(/can be added up/);
    const usual = screen.getByRole("list", { name: "Usual cuts, strongest first" });
    expect(within(usual).getAllByRole("listitem").map((li) => li.textContent)).toEqual([
      "Zone · explains 70% of changes",
      "State · explains 30% of changes",
    ]);
  });

  it("never lets a personal-data cut be ticked", async () => {
    const { patches } = serve(sheet());
    const { user } = renderWithModel(<RcaSheetPanel metricId={METRIC} />);
    const phone = await screen.findByRole("checkbox", { name: /Phone/ });
    expect(phone).toBeDisabled();
    expect(phone).not.toBeChecked();
    await user.click(phone);
    expect(phone).not.toBeChecked();
    expect(patches).toEqual([]);
  });

  it("unticks an allowed cut", async () => {
    const { patches } = serve(sheet());
    const { user } = renderWithModel(<RcaSheetPanel metricId={METRIC} />);
    await user.click(await screen.findByRole("checkbox", { name: /State/ }));
    await waitFor(() => {
      expect(patches).toEqual([{ allowed_field_ids: [ZONE] }]);
    });
    await waitFor(() => {
      expect(screen.getByRole("checkbox", { name: /State/ })).not.toBeChecked();
    });
  });

  it("approves the sheet", async () => {
    const calls = serve(sheet());
    const { user } = renderWithModel(<RcaSheetPanel metricId={METRIC} />);
    await user.click(await screen.findByRole("button", { name: "Approve sheet" }));
    await waitFor(() => {
      expect(calls.approvedCount()).toBe(1);
    });
  });

  it("shows empty states when parts are missing", async () => {
    serve(sheet({ season: null, noise: null, formula: null, drivers: [], allowed_cuts: [], blocked_cuts: [], cuts_checked: false }));
    renderWithModel(<RcaSheetPanel metricId={METRIC} />);
    expect(await screen.findByText("Not enough history for a season check.")).toBeInTheDocument();
    expect(screen.getByText("Not enough history to know the normal change.")).toBeInTheDocument();
    expect(screen.getByText("No formula found for this metric.")).toBeInTheDocument();
  });

  it("hides the approve button from people who can't review", async () => {
    serve(sheet());
    renderWithModel(<RcaSheetPanel metricId={METRIC} />, { canReview: false });
    await screen.findByText("How to explain Sales");
    expect(screen.queryByRole("button", { name: "Approve sheet" })).not.toBeInTheDocument();
    expect(screen.getByRole("checkbox", { name: /Zone/ })).toBeDisabled();
  });
});
