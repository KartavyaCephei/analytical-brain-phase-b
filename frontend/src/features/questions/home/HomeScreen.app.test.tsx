import { screen, waitFor, within } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { afterEach, beforeEach, expect, it } from "vitest";
import { home, mainBlock } from "../../../mocks/home";
import { me } from "../../../mocks/me";
import { server } from "../../../mocks/server";
import { renderApp } from "../../../test/render";
import { features } from "../shell/features";

const before = features.home;
beforeEach(() => { features.home = true; });
afterEach(() => { features.home = before; });

type Run = { view: string; body: { period_days?: number; filters?: { dimension: string; value: string }[] } };
function open(hash = "#home") {
  const runs: Run[] = [];
  const calls: string[] = [];
  server.events.on("request:start", ({ request }) => {
    const url = new URL(request.url);
    calls.push(request.method + " " + url.pathname.replace("/api", "") + url.search);
    const view = /^\/api\/views\/(.*)\/run$/.exec(decodeURIComponent(url.pathname))?.[1];
    if (view) void request.clone().json().then((body) => runs.push({ view, body: body as Run["body"] }));
  });
  return { runs, calls, ...renderApp(hash) };
}
const ready = () => screen.findByRole("heading", { name: "Region: North" });
const base = ["std:sales:focus", "std:sales:main", "std:sales:margin", "std:sales:orders", "std:sales:ranking", "std:sales:units"];

it("HOM-1, HOM-2: shows the head and runs each view of the server with the period", async () => {
  const { runs, user } = open();
  await ready();
  expect(screen.getByText("24 December 2026 · Example Stores · Sales")).toBeVisible();
  expect(runs.filter((r) => !r.view.endsWith("_detail")).map((r) => r.view).sort()).toEqual(base);
  expect(runs.every((r) => r.body.period_days === 30)).toBe(true);
  expect(screen.queryByLabelText("Area")).toBeNull();
  runs.length = 0;
  await user.selectOptions(screen.getByLabelText("Period"), "7 days");
  await waitFor(() => { expect(runs).toHaveLength(7); });
  expect(runs.every((r) => r.body.period_days === 7)).toBe(true);
});

it("HOM-3: the legend has the text of the server for each part; form and highlight are of the browser", async () => {
  const { user, runs } = open();
  const online = await screen.findByRole("button", { name: /Online/ });
  expect(online).toHaveTextContent("€172,000");
  expect(screen.getByRole("button", { name: /Store/ })).toHaveTextContent("€240,000");
  await ready();
  const sent = runs.length;
  await user.click(online);
  expect(online).toHaveAttribute("aria-pressed", "true");
  await user.click(online);
  expect(online).toHaveAttribute("aria-pressed", "false");
  await user.click(screen.getByRole("button", { name: "Columns" }));
  expect(screen.getByRole("button", { name: "Columns" })).toHaveAttribute("aria-pressed", "true");
  expect(runs).toHaveLength(sent);
});

it("HOM-3: without totals the parts have only their names; without texts there is the table", async () => {
  const chart = mainBlock.chart;
  if (!chart?.data) throw new Error("no chart");
  const { data } = chart;
  server.use(http.post("/api/views/std\\:sales\\:main/run", () => HttpResponse.json({ ...mainBlock, chart: { ...chart, data: { ...data, series_total_text: null } } })));
  const first = open();
  expect(await screen.findByRole("button", { name: "Online" })).toHaveTextContent(/^Online$/);
  first.unmount();
  server.use(http.post("/api/views/std\\:sales\\:main/run", () => HttpResponse.json({ ...mainBlock, chart: { ...chart, data: { ...data, text: null } } })));
  open();
  expect(await screen.findByRole("region", { name: "Net sales by channel over time" })).toBeVisible();
  expect(screen.queryByRole("button", { name: "Flow" })).toBeNull();
});

it("SAV-8: a block that failed is tried again alone", async () => {
  let fails = true;
  server.use(http.post("/api/views/std\\:sales\\:focus/run", () => (fails ? HttpResponse.json({ detail: "internal_error" }, { status: 500 }) : undefined)));
  const { user, runs } = open();
  await ready();
  const again = await screen.findByRole("button", { name: "Try again" });
  fails = false;
  runs.length = 0;
  await user.click(again);
  expect(await screen.findByRole("button", { name: /East fell/ })).toBeVisible();
  expect(runs.map((r) => r.view)).toEqual(["std:sales:focus"]);
});

it("HOM-6: the detail runs for the first value of the list, then for the chosen one, with the page filter", async () => {
  const { user, runs } = open();
  await ready();
  const last = () => runs.filter((r) => r.view === "std:sales:ranking_detail").at(-1)?.body.filters;
  expect(last()).toEqual([{ dimension: "d.name", value: "North" }]);
  await user.selectOptions(await screen.findByLabelText("Region"), "East");
  expect(await screen.findByRole("heading", { name: "Region: East" })).toBeVisible();
  runs.length = 0;
  await user.selectOptions(screen.getByLabelText("Product range"), "Outdoor");
  await waitFor(() => { expect(runs.map((r) => r.view).sort()).toEqual(["std:sales:ranking", "std:sales:ranking_detail"]); });
  expect(last()).toEqual([{ dimension: "d.name", value: "East" }, { dimension: "d.range", value: "Outdoor" }]);
  expect(runs.find((r) => r.view === "std:sales:ranking")?.body.filters).toEqual([{ dimension: "d.range", value: "Outdoor" }]);
});

it("HOM-5: a click in focus asks the question of the server in a new chat", async () => {
  const { user } = open();
  await user.click(await screen.findByRole("button", { name: /East fell/ }));
  expect(location.hash).toMatch(/^#chat\//);
  expect((await screen.findAllByText("Net sales in East by month")).length).toBeGreaterThan(0);
});

it("HOM-7: the desk has the dashboards, the pinned one first; the watchlist is a section", async () => {
  const { user } = open();
  const desk = within(await screen.findByRole("region", { name: "On your desk" }));
  await desk.findByRole("button", { name: "Sales overview" });
  expect(desk.getAllByRole("button").map((b) => b.textContent)).toEqual(["All dashboards ", "Sales overview", "Regional reach", "Quarterly plan"]);
  expect(await screen.findByText("Triggered")).toBeVisible();
  await user.click(desk.getByRole("button", { name: "Regional reach" }));
  expect(location.hash).toBe("#board/b-2");
});

it("HOM-8: no page settings: says so, runs nothing", async () => {
  server.use(http.get("/api/home", () => HttpResponse.json({ ...home, sections: { kpis: [] } })));
  const { user, runs } = open();
  expect(await screen.findByText("This page is not set up yet")).toBeVisible();
  expect(runs).toEqual([]);
  await user.click(screen.getByRole("button", { name: /Ask a question/ }));
  expect(location.hash).toBe("#ask");
});

it("HOM-1: the area is a choice only when there is more than one", async () => {
  server.use(http.get("/api/me", () => HttpResponse.json({ ...me, areas: [...me.areas, { name: "stock", label: "Stock" }] })));
  const { user, calls } = open();
  await ready();
  expect(calls).toContain("GET /home?area=sales");
  await user.selectOptions(screen.getByLabelText("Area"), "Stock");
  await waitFor(() => { expect(calls).toContain("GET /home?area=stock"); });
});

it("says when the page cannot be loaded, and tries again", async () => {
  server.use(http.get("/api/home", () => HttpResponse.json({ detail: "internal_error" }, { status: 500 }), { once: true }));
  const { user } = open();
  expect(await screen.findByText("Home could not be loaded")).toBeVisible();
  await user.click(screen.getByRole("button", { name: "Try again" }));
  await ready();
});

it("is in the menu in place of the watchlist, and is not there without the switch", async () => {
  const first = open("#ask");
  const menu = within(await screen.findByRole("navigation", { name: "Pages" }));
  expect(menu.getAllByRole("button").map((b) => b.textContent)).toEqual(["Home", "Ask", "Dashboards"]);
  first.unmount();
  features.home = false;
  const { calls } = open();
  expect(await screen.findByRole("heading", { name: "What would you like to know?" })).toBeVisible();
  expect(screen.queryByRole("button", { name: "Home" })).toBeNull();
  expect(calls.filter((c) => c.includes("/home"))).toEqual([]);
});
