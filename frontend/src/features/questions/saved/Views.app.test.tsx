import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { delay, http, HttpResponse } from "msw";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { kpi, card, bars, reply, rowsData, table, type Card } from "../../../mocks/make";
import { server } from "../../../mocks/server";
import { renderApp } from "../../../test/render";
import { TurnView } from "../answer/TurnView";
import { features } from "../shell/features";
import { ExtraBlocks } from "./ExtraBlocks";
import { SortedTable } from "./SortedTable";

const { views, boards } = features;
// The pin alone; with dashboards it also opens a dialog (BoardsRoute.app.test.tsx).
beforeEach(() => { features.boards = false; });
afterEach(() => {
  features.boards = boards;
  vi.restoreAllMocks();
  features.views = views;
});

type Sent = { call: string; body: unknown };
function requests() {
  const seen: Sent[] = [];
  server.events.on("request:start", ({ request }) => {
    const call = request.method + " " + decodeURIComponent(new URL(request.url).pathname.replace("/api", ""));
    const one: Sent = { call, body: undefined };
    seen.push(one);
    if (request.method === "POST") void request.clone().json().then((b: unknown) => (one.body = b));
  });
  return seen;
}
const calls = (seen: Sent[]) => seen.map((s) => s.call);

function answer(part: Partial<Card> = {}) {
  const one = card({
    sub_question_id: "sq_a",
    kpi_cards: [kpi("Empty", "-", null, { data: null }), kpi("Count", "12", 12)],
    charts: [bars("By part", [["A", 2], ["B", 1]])],
    tables: [table("Parts", rowsData(["Part", "Value"], [["A", 2], ["B", 1]]))],
    ...part,
  });
  const actions = { ask: vi.fn(), retry: vi.fn(), clarify: vi.fn() };
  render(<TurnView last turn={{ key: "k", question: "Q", response: reply([one], { turn_id: "T-1" }) }} actions={actions} />);
  return userEvent.setup();
}
const pins = () => screen.queryAllByRole("button", { name: /^Pin / });

describe("pin button (SAV-1, DSH-4)", () => {
  it("stands on KPI cards, charts and tables, and sends list and index", async () => {
    features.views = true;
    const seen = requests();
    const user = answer();
    expect(pins().map((b) => b.getAttribute("aria-label"))).toEqual(["Pin Count", "Pin By part", "Pin Parts"]);
    for (const name of ["Pin Count", "Pin By part", "Pin Parts"]) await user.click(screen.getByRole("button", { name }));
    await waitFor(() => { expect(screen.getAllByText(/^Saved: /)).toHaveLength(3); });
    expect(seen.map((s) => s.body)).toEqual([
      { turn_id: "T-1", card_id: "sq_a", list: "kpi_cards", index: 1 },
      { turn_id: "T-1", card_id: "sq_a", list: "charts", index: 0 },
      { turn_id: "T-1", card_id: "sq_a", list: "tables", index: 0 },
    ]);
  });

  it("sends once for a double click and shows the title of the server", async () => {
    features.views = true;
    let posts = 0;
    server.use(http.post("/api/views", async () => {
      posts++;
      await delay(30);
      return HttpResponse.json({ view_id: "v-9", title: "Title of the server", fixed_period: false }, { status: 201 });
    }));
    const user = answer({ kpi_cards: [], charts: [] });
    await user.dblClick(screen.getByRole("button", { name: "Pin Parts" }));
    expect(await screen.findByText("Saved: Title of the server")).toBeVisible();
    expect(posts).toBe(1);
  });

  it("says when the answer cannot be pinned", async () => {
    features.views = true;
    server.use(http.post("/api/views", () => HttpResponse.json({ detail: "not_pinnable" }, { status: 422 })));
    const user = answer({ kpi_cards: [], charts: [] });
    await user.click(screen.getByRole("button", { name: "Pin Parts" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("This result cannot be pinned.");
  });

  it("is not there without the server part, nor on a card that is not a data card", () => {
    features.views = false;
    answer();
    expect(pins()).toEqual([]);
  });

  it("is not on a card of another route", () => {
    features.views = true;
    answer({ route: "explain" });
    expect(pins()).toEqual([]);
  });
});

/** Every observed place is in view at once. */
function inView() {
  vi.spyOn(window, "IntersectionObserver").mockImplementation(function (this: IntersectionObserver, callback: IntersectionObserverCallback) {
    return {
      observe: () => { callback([{ isIntersecting: true } as IntersectionObserverEntry], this); },
      disconnect: () => undefined,
    } as unknown as IntersectionObserver;
  });
}
const extras = () =>
  render(
    <QueryClientProvider client={new QueryClient()}>
      <ExtraBlocks turnId="T-1" cardId="sq_a" />
    </QueryClientProvider>,
  );

describe("extra blocks (SAV-12, SAV-8)", () => {
  it("asks for nothing before the place comes into view", async () => {
    features.views = true;
    const seen = requests();
    extras();
    await act(() => delay(30));
    expect(seen).toEqual([]);
  });

  it("asks for nothing without the server part", async () => {
    features.views = false;
    inView();
    const seen = requests();
    extras();
    await act(() => delay(30));
    expect(seen).toEqual([]);
  });

  it("runs the blocks of now at once and the others once, when they are opened", async () => {
    features.views = true;
    inView();
    const seen = requests();
    const user = userEvent.setup();
    extras();
    expect(await screen.findByRole("region", { name: "Period comparison" })).toBeVisible();
    await waitFor(() => { expect(screen.queryByRole("status", { name: /^Loading/ })).toBeNull(); });
    const later = "POST /views/x:T-1:sq_a:split_over_time/run";
    expect(calls(seen)).toContain("GET /turns/T-1/cards/sq_a/extras");
    expect(calls(seen)).not.toContain(later);
    const summary = screen.getByText("By split over time", { selector: "summary" });
    await user.click(summary);
    await waitFor(() => { expect(calls(seen)).toContain(later); });
    await user.click(summary);
    await user.click(summary);
    expect(calls(seen).filter((c) => c === later)).toHaveLength(1);
  });

  it("a block that fails is tried again alone", async () => {
    features.views = true;
    inView();
    server.use(http.post("/api/views/:id/run", ({ params }) =>
      String(params.id).endsWith("kpis") ? HttpResponse.json({ detail: "internal_error" }, { status: 500 }) : undefined,
    ));
    const user = userEvent.setup();
    extras();
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Period comparison could not be loaded");
    expect(screen.getAllByRole("alert")).toHaveLength(1);
    server.resetHandlers();
    await user.click(within(alert).getByRole("button", { name: "Try again" }));
    await waitFor(() => { expect(screen.queryByRole("alert")).toBeNull(); });
  });

  it("shows nothing when the list itself fails", async () => {
    features.views = true;
    inView();
    server.use(http.get("/api/turns/:t/cards/:c/extras", () => HttpResponse.json({ detail: "internal_error" }, { status: 500 })));
    const seen = requests();
    const { container } = extras();
    await waitFor(() => { expect(seen).toHaveLength(1); });
    await act(() => delay(30));
    expect(container).toHaveTextContent("");
  });

  it("the answer of the app does not wait for them", async () => {
    features.views = true;
    inView();
    server.use(http.get("/api/turns/:t/cards/:c/extras", async () => { await delay("infinite"); return undefined; }));
    const { user } = renderApp("#ask");
    await user.type(await screen.findByLabelText("Your question"), "Net sales by region{Enter}");
    expect(await screen.findByRole("heading", { level: 1, name: /Net sales/ })).toBeVisible();
  });
});

const cut = rowsData(["Part", "Value"], [["A", 2], ["B", 1]]);
const sorted = (first: string) => ({
  view_id: "v-1", title: "Parts", subtitle: "", status: "ok", truncated: true,
  table: { ...table("Parts", rowsData(["Part", "Value"], [[first, 9]])), truncated: true },
});
const firstCell = () => within(screen.getAllByRole("row")[1] as HTMLElement).getAllByRole("cell")[0]?.textContent;
const list = (truncated = true) =>
  render(<SortedTable label="Parts" data={cut} truncated={truncated} totals={null} turnId="T-1" cardId="sq_a" index={0} />);
const made = () => http.post("/api/views", () => HttpResponse.json({ view_id: "v-1", title: "Parts", fixed_period: false }, { status: 201 }));

describe("sort of a cut list (SAV-10)", () => {
  it("makes the view once and runs it with the sort", async () => {
    features.views = true;
    const bodies: unknown[] = [];
    server.use(made(), http.post("/api/views/:id/run", async ({ request }) => {
      bodies.push(await request.json());
      return HttpResponse.json(sorted("Z"));
    }));
    const seen = requests();
    const user = userEvent.setup();
    list();
    await user.click(screen.getByRole("button", { name: "Value" }));
    await waitFor(() => { expect(firstCell()).toBe("Z"); });
    expect(screen.getByRole("columnheader", { name: "Value" })).toHaveAttribute("aria-sort", "descending");
    await user.click(screen.getByRole("button", { name: "Value" }));
    await waitFor(() => { expect(screen.getByRole("columnheader", { name: "Value" })).toHaveAttribute("aria-sort", "ascending"); });
    expect(bodies).toEqual([{ sort: { column: "m.value", direction: "desc" } }, { sort: { column: "m.value", direction: "asc" } }]);
    expect(calls(seen).filter((c) => c === "POST /views")).toHaveLength(1);
    expect(screen.getByText("Only the first 1 rows")).toBeVisible();
  });

  it("keeps the old rows while it loads and after a failure, with a retry", async () => {
    features.views = true;
    server.use(made(), http.post("/api/views/:id/run", async () => {
      await delay(30);
      return HttpResponse.json({ detail: "internal_error" }, { status: 500 });
    }));
    const user = userEvent.setup();
    list();
    await user.click(screen.getByRole("button", { name: "Value" }));
    expect(screen.getByRole("status")).toHaveTextContent("Sorting…");
    expect(firstCell()).toBe("A");
    expect(await screen.findByRole("alert")).toHaveTextContent("The server had an error.");
    expect(firstCell()).toBe("A");
    server.use(http.post("/api/views/:id/run", () => HttpResponse.json(sorted("Z"))));
    await user.click(screen.getByRole("button", { name: "Try again" }));
    await waitFor(() => { expect(firstCell()).toBe("Z"); });
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("shows the sentence of the server for a block that is not ok", async () => {
    features.views = true;
    server.use(made(), http.post("/api/views/:id/run", () =>
      HttpResponse.json({ view_id: "v-1", title: "Parts", subtitle: "", status: "no_access", message: "Sentence of the server." }),
    ));
    const user = userEvent.setup();
    list();
    await user.click(screen.getByRole("button", { name: "Value" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Sentence of the server.");
    expect(firstCell()).toBe("A");
  });

  it("a second click wins over the first reply", async () => {
    features.views = true;
    let runs = 0;
    server.use(made(), http.post("/api/views/:id/run", async () => {
      const n = ++runs;
      await delay(n === 1 ? 80 : 10);
      return HttpResponse.json(sorted(n === 1 ? "OLD" : "NEW"));
    }));
    const user = userEvent.setup();
    list();
    await user.click(screen.getByRole("button", { name: "Value" }));
    await waitFor(() => { expect(runs).toBe(1); });
    await user.click(screen.getByRole("button", { name: "Value" }));
    await waitFor(() => { expect(firstCell()).toBe("NEW"); });
    await act(() => delay(120));
    expect(firstCell()).toBe("NEW");
  });

  it("without the server part a cut list does not sort; a complete one sorts in the browser", async () => {
    features.views = false;
    const { unmount } = list();
    expect(within(screen.getAllByRole("row")[0] as HTMLElement).queryByRole("button")).toBeNull();
    unmount();
    features.views = true;
    const seen = requests();
    list(false);
    await userEvent.click(screen.getByRole("button", { name: "Value" }));
    await userEvent.click(screen.getByRole("button", { name: "Value" }));
    expect(firstCell()).toBe("B");
    expect(seen).toEqual([]);
  });
});

it("D-1, CNV-5: an old chat runs no block by itself; a click loads them", async () => {
  features.views = true;
  inView();
  const seen = requests();
  const { user } = renderApp("#chat/c-2");
  await screen.findByText("You no longer have access to this answer.");
  await act(() => delay(50));
  expect(calls(seen).filter((c) => /extras|views/.test(c))).toEqual([]);
  await user.click(screen.getByRole("button", { name: "Show more about this" }));
  await waitFor(() => { expect(calls(seen).filter((c) => c.includes("/run"))).toHaveLength(2); });
});

it("pins the kind of chart that the user has chosen, also after the main one", async () => {
  features.views = true;
  const seen = requests();
  const main = bars("By part", [["A", 2], ["B", 1]]);
  const user = answer({ kpi_cards: [], tables: [], charts: [{ ...main, alternatives: [{ ...main, kind: "donut" }] }] });
  await user.click(screen.getByRole("button", { name: "Pin By part" }));
  await screen.findByText(/^Saved: /);
  await user.selectOptions(screen.getByLabelText("Chart type"), "Donut");
  await user.click(screen.getByRole("button", { name: "Pin By part" }));
  await waitFor(() => { expect(seen.at(-1)?.body).toEqual({ turn_id: "T-1", card_id: "sq_a", list: "charts", index: 0, chart_kind: "donut" }); });
});

it("a block with an error shows that it loads again", async () => {
  const { useBlock } = await import("./useBlock");
  const { SlotBlock } = await import("../boards/BlockBody");
  let runs = 0;
  server.use(http.post("/api/views/:id/run", async () => {
    await delay(40);
    const head = { view_id: "v", title: "T", subtitle: "" };
    return HttpResponse.json(++runs === 1 ? { ...head, status: "error", message: "Failed." } : { ...head, status: "empty", message: "No rows." });
  }));
  const One = () => <SlotBlock title="T" slot={useBlock("v")} />;
  render(<QueryClientProvider client={new QueryClient()}><One /></QueryClientProvider>);
  await userEvent.click(await screen.findByRole("button", { name: "Try again" }));
  expect(await screen.findByRole("status", { name: "Loading T" })).toBeVisible();
  expect(await screen.findByText("No rows.")).toBeVisible();
});
