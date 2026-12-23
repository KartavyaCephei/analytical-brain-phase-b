import {
  allowedChart,
  chooseChart,
  required,
  splitSeries,
  turn,
} from "./model";
import { screen, within } from "@testing-library/react";
import { it, expect, vi, afterEach } from "vitest";
import { resetMockState } from "../../mocks/handlers";
import { renderApp } from "../../test/render";

vi.mock("./plots", () => ({
  AnswerPlot: () => null,
  Line: () => null,
  Drivers: () => null,
  Fan: () => null,
  Flow: () => null,
}));
afterEach(() => {
  vi.unstubAllGlobals();
  history.replaceState(null, "", location.pathname);
  localStorage.clear();
});

it("keeps the original question and follow-up in the thread through both pending and completed answers", async () => {
  const scroll = vi.fn();
  vi.stubGlobal("scrollTo", scroll);
  resetMockState({ stage: "published", role: "admin" });
  const { user } = renderApp("/questions");
  const original = "Show revenue for Gujarat";
  const follow = "Why did it change?";
  await user.type(
    await screen.findByLabelText("Your question"),
    original + "{Enter}",
  );
  expect(await screen.findByText("Reading your question")).toBeVisible();
  expect(
    within(screen.getByRole("region", { name: "Chat transcript" })).getByText(
      original,
    ),
  ).toBeVisible();
  await user.click(screen.getByText("Show answer"));
  await user.type(
    await screen.findByLabelText("Your question"),
    follow + "{Enter}",
  );
  expect(await screen.findByText("Reading your question")).toBeVisible();
  expect(
    within(screen.getByRole("region", { name: "Chat transcript" })).getByText(
      original,
    ),
  ).toBeVisible();
  expect(screen.getByText(follow)).toBeVisible();
  await user.click(screen.getByText("Show answer"));
  const rail = await screen.findByRole("navigation", { name: "Chat history" });
  expect(within(rail).getByText(original)).toBeVisible();
  expect(within(rail).queryByText(follow)).toBeNull();
  expect(scroll).not.toHaveBeenCalled();
  expect(await screen.findByText("What moved the number")).toBeVisible();
  expect(
    within(screen.getByRole("region", { name: "Chat transcript" })).getByText(
      original,
    ),
  ).toBeVisible();
  expect(screen.getByText(follow)).toBeVisible();
  expect(screen.getByText("Period comparison")).toBeVisible();
});

it("keeps the market rankings and watchlist in the daily brief, without a map", async () => {
  vi.stubGlobal("scrollTo", vi.fn());
  resetMockState({ stage: "published", role: "admin" });
  const { user } = renderApp("/questions");
  await user.click(await screen.findByRole("button", { name: "Home" }));
  for (const name of ["Daily brief", "Markets", "Market rankings", "Watchlist"])
    expect(await screen.findByRole("heading", { name })).toBeVisible();
  const markets = within(
    required(document.getElementById("markets") ?? undefined),
  );
  expect(markets.getByRole("table")).toBeVisible();
  expect(markets.queryByText(/Boundary sources/)).toBeNull();
  expect(markets.queryByRole("button", { name: "Growth" })).toBeNull();
});

it("drops map blocks from dashboards saved before the map was removed", async () => {
  vi.stubGlobal("scrollTo", vi.fn());
  resetMockState({ stage: "published", role: "admin" });
  const saved = JSON.stringify([
    {
      id: "one",
      title: "Old board",
      updated: 1,
      tiles: ["Map", "Markets"].map((kind) => ({
        id: kind,
        kind,
        a: turn("How are sales performing across India?"),
      })),
    },
  ]);
  const read = vi
    .spyOn(Storage.prototype, "getItem")
    .mockImplementation((key) => (key.endsWith("/boards") ? saved : null));
  const { user } = renderApp("/questions");
  await user.click(await screen.findByRole("button", { name: "Dashboards" }));
  await user.click(
    await screen.findByRole("button", { name: "Preview Old board" }),
  );
  expect(await screen.findByRole("heading", { name: "Markets" })).toBeVisible();
  expect(screen.queryByRole("heading", { name: "Map" })).toBeNull();
  read.mockRestore();
});

it.each([
  ["sales by state", "Treemap"],
  ["show channel share", "Donut"],
  ["daily intensity", "Heatmap"],
  ["order conversion", "Funnel"],
  ["sales vs orders", "Scatter"],
  ["why sales changed", "Waterfall"],
  ["channels over time", "Stacked columns"],
])("chooses a view for %s", (q, chart) => {
  expect(chooseChart(q)).toBe(chart);
});

it("keeps daily channel totals nonnegative and reconciled", () => {
  const channels = splitSeries(Array<number>(90).fill(100));
  for (let i = 0; i < 90; i++) {
    const values = channels.map((c) => c[i] ?? -1);
    expect(Math.min(...values)).toBeGreaterThanOrEqual(0);
    expect(values.reduce((a, b) => a + b, 0)).toBeCloseTo(100);
  }
});

it.each(["Treemap", "Donut", "Heatmap", "Stacked columns"] as const)(
  "never splits an average by channel in a %s",
  (chart) => {
    expect(allowedChart(chart, 3, "Gujarat")).toBe("Line");
    expect(allowedChart(chart, 0, "Gujarat")).toBe(chart);
  },
);

it("keeps an average by market when all markets are shown", () => {
  expect(allowedChart("Treemap", 3, "All India")).toBe("Treemap");
  expect(allowedChart("Donut", 3, "All India")).toBe("Line");
});

it("shows a pinned average as a line when the dashboard is one market, and names the pinned chart", async () => {
  vi.stubGlobal("scrollTo", vi.fn());
  resetMockState({ stage: "published", role: "admin" });
  const { user } = renderApp("/questions");
  await user.type(
    await screen.findByLabelText("Your question"),
    "average order value by state across India{Enter}",
  );
  await user.click(await screen.findByText("Show answer"));
  await user.click(
    await screen.findByRole("button", { name: "Save Treemap to dashboard" }),
  );
  const dialog = within(await screen.findByRole("dialog"));
  await user.click(dialog.getByRole("button", { name: /Sales overview/ }));
  await user.click(screen.getByRole("button", { name: "Dashboards" }));
  await user.click(
    await screen.findByRole("button", { name: "Preview Sales overview" }),
  );
  expect(
    await screen.findByRole("heading", { name: "Avg. order value · Treemap" }),
  ).toBeVisible();
  await user.selectOptions(screen.getByLabelText("Market"), "Gujarat");
  expect(
    await screen.findByRole("heading", { name: "Avg. order value · Line" }),
  ).toBeVisible();
});

it("shows evidence for the answer and returns to the same response", async () => {
  vi.stubGlobal("scrollTo", vi.fn());
  resetMockState({ stage: "published", role: "admin" });
  history.replaceState(null, "", "#answer");
  const { user } = renderApp("/questions");
  await user.click(await screen.findByRole("button", { name: "Evidence" }));
  const evidence = within(screen.getByRole("region", { name: "Evidence" }));
  expect(evidence.getByText("How this answer was built")).toBeVisible();
  expect(evidence.getByText(/Simulated/)).toBeVisible();
  for (const value of [
    "3.84 s",
    "$0.0126",
    "0.42 s",
    "1.08 s",
    "1.96 s",
    "0.38 s",
    "$0.0006",
    "$0.0024",
    "$0.0091",
    "$0.0005",
  ]) {
    expect(evidence.getByText(value)).toBeVisible();
  }
  expect(evidence.getAllByText(/^GPT-/)).toHaveLength(4);
  await user.click(evidence.getByText("Interpret the question"));
  expect(evidence.getByText("Dimensions")).toBeVisible();
  await user.click(evidence.getByText("Set the data scope"));
  for (const label of ["Tables and columns", "Joins", "Filters"])
    expect(evidence.getByText(label)).toBeVisible();
  await user.click(evidence.getByText("Calculate the result"));
  expect(evidence.getByText(/FROM sales.invoice_lines/)).toBeVisible();
  await user.click(evidence.getByText("Choose the initial chart"));
  expect(evidence.getByText("Chart mapping")).toBeVisible();
  expect(evidence.getByText(/Add up net invoice values/)).toBeVisible();
  await user.click(screen.getByRole("button", { name: "Close" }));
  expect(screen.getByText("Period comparison")).toBeVisible();
});
