import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { Schemas } from "../../../api/client";
import { http, HttpResponse } from "msw";
import { DRIVER_CARD_IDS, MOCK_DRIVERS } from "../../../mocks/modelData";
import { server } from "../../../mocks/server";
import { setModelVariant } from "../../../mocks/modelHandlers";
import { DriversPanel } from "./DriversPanel";
import { ModelContext, type FullModelContext } from "./modelContext";

type Card = Schemas["ReviewCard"];

// jsdom cannot draw SVG charts; the charts' own tests check what they draw.
vi.mock("echarts-for-react/lib/core", () => ({ default: () => <div data-testid="echart" /> }));

/** The Review 3 card behind a driver, as the screen's card list would have it. */
function driverCard(id: string, status: Card["status"] = "needs_you"): Card {
  return {
    id,
    kind: "confirm",
    section: "drivers",
    title: "What drives this number",
    technical_name: null,
    proposal: null,
    confidence: "high",
    impact: null,
    evidence: { why: [], numbers: [], samples: [], chart: null, source: "data", details: {} },
    options: [],
    status,
    answered_by: null,
    review: 3,
    object_type: "driver",
    object_id: null,
    reject_reason: null,
    answer: null,
    answered_at: null,
    edited: false,
    waiting_for: null,
  };
}

/** The screen's card actions: every driver has its card, and `act` is recorded. */
function withCards(cards: Card[] = Object.values(DRIVER_CARD_IDS).map((id) => driverCard(id))) {
  const act = vi.fn<FullModelContext["act"]>();
  const byId = new Map(cards.map((c) => [c.id, c]));
  const context: Partial<FullModelContext> = {
    cardFor: (item) => (item.card_id === null ? undefined : byId.get(item.card_id)),
    stateOf: (item) => (item.card_id === null ? item.review_state : (byId.get(item.card_id)?.status ?? item.review_state)),
    canActOn: () => true,
    act,
  };
  return { act, context };
}

function renderPanel(context: Partial<FullModelContext> = {}) {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  const value: FullModelContext = {
    showTechnical: false,
    canEditMetrics: true,
    canEditRules: true,
    canReview: true,
    notAvailable: () => undefined,
    cardFor: () => undefined,
    stateOf: (item) => item.review_state,
    canActOn: () => false,
    act: () => undefined,
    ...context,
  };
  const user = userEvent.setup();
  render(
    <QueryClientProvider client={queryClient}>
      <ModelContext.Provider value={value}>
        <DriversPanel />
      </ModelContext.Provider>
    </QueryClientProvider>,
  );
  return { user };
}

async function card(name: string) {
  return screen.findByRole("article", { name });
}

beforeEach(() => {
  setModelVariant("default");
});

afterEach(() => {
  setModelVariant("default");
});

describe("What drives your numbers", () => {
  it("shows a loading placeholder, then one card per metric", async () => {
    renderPanel();
    expect(screen.getByRole("status")).toHaveTextContent("Loading what drives your numbers…");
    await card("Tertiary Volume");
    expect(screen.getAllByRole("article")).toHaveLength(6);
  });

  it("shows what a metric is made of, in metric names, and that it adds up", async () => {
    renderPanel();
    const tertiary = await card("Tertiary Volume");
    const madeOf = within(tertiary).getByRole("group", { name: "Made up of:" });
    await waitFor(() => {
      expect(madeOf).toHaveTextContent("Active Retailers × Coils Scanned");
    });
    expect(madeOf).toHaveTextContent("adds up");
  });

  it("warns in words when the parts don't add up, and says nothing when it wasn't checked", async () => {
    renderPanel();
    const sales = await card("Primary Sales Value");
    await waitFor(() => {
      expect(within(sales).getByRole("group", { name: "Made up of:" })).toHaveTextContent("Confirmed Orders × Achievement %");
    });
    expect(within(sales).getByText("Doesn't add up")).toBeInTheDocument();
    const achievement = await card("Achievement %");
    const madeOf = within(achievement).getByRole("group", { name: "Made up of:" });
    expect(madeOf).not.toHaveTextContent("adds up");
    expect(madeOf).not.toHaveTextContent("Doesn't add up");
    // No parts: no "Made up of" line at all.
    expect(within(await card("Confirmed Orders")).queryByRole("group", { name: "Made up of:" })).not.toBeInTheDocument();
  });

  it("says in a plain sentence what moves it, strongest first, with a chart and a text summary", async () => {
    renderPanel();
    const tertiary = await card("Tertiary Volume");
    expect(within(tertiary).getByRole("group", { name: "What moves it:" })).toHaveTextContent(
      "When Tertiary Volume goes up or down, it is mostly because of: Zone (about half), Product group (21%), Area sales manager (17%).",
    );
    expect(within(tertiary).getByTestId("echart")).toBeInTheDocument();
    expect(
      within(tertiary).getByText("Zone accounts for 52% of the ups and downs in Tertiary Volume, Product group 21% and Area sales manager 17%."),
    ).toBeInTheDocument();
    expect(tertiary).not.toHaveTextContent(/dimension|explained by|share of the changes/i);
  });

  it("says what it is compared with and the outside factors in plain sentences", async () => {
    renderPanel();
    const tertiary = await card("Tertiary Volume");
    expect(within(tertiary).getByRole("group", { name: "How we check it:" })).toHaveTextContent(
      "We compare Tertiary Volume with the target and with the same month last year.",
    );
    expect(within(tertiary).getByRole("group", { name: "Things outside your data we'll watch:" })).toHaveTextContent(
      "Festival dates, Monsoon months",
    );
    const active = await card("Active Retailers");
    expect(within(active).getByRole("group", { name: "How we check it:" })).toHaveTextContent(
      "We compare Active Retailers with other regions and with a fixed level.",
    );
    expect(within(await card("Coils Scanned")).getByRole("group", { name: "How we check it:" })).toHaveTextContent(
      "We compare Coils Scanned with what is usual for this time of year.",
    );
    // No outside factors: the line is left out.
    expect(
      within(await card("Coils Scanned")).queryByRole("group", { name: "Things outside your data we'll watch:" }),
    ).not.toBeInTheDocument();
  });

  it("shows one card per metric when it has several drivers, with all of them together", async () => {
    const base = MOCK_DRIVERS.find((d) => d.metric_name === "Tertiary Volume");
    if (base === undefined) throw new Error("fixture");
    const first = { ...base, explained_by: [{ field_id: "f-sku", name: "SKU Code", share: 0.495 }], card_id: "c-sku" };
    const second = {
      ...base,
      id: "d71e0001-0003-4c00-9000-0000000000ff",
      explained_by: [{ field_id: "f-dist", name: "Distributor Code", share: 0.489 }],
      card_id: "c-dist",
    };
    server.use(
      http.get("*/api/model/drivers", () => HttpResponse.json({ total: 2, offset: 0, limit: 100, items: [first, second] })),
    );
    const { act, context } = withCards([driverCard("c-sku"), driverCard("c-dist")]);
    const { user } = renderPanel(context);
    const tertiary = await card("Tertiary Volume");
    expect(screen.getAllByRole("article")).toHaveLength(1);
    expect(within(tertiary).getByRole("group", { name: "What moves it:" })).toHaveTextContent(
      "SKU Code (about half), Distributor Code (about half)",
    );
    await user.click(within(tertiary).getByRole("button", { name: "Confirm what drives Tertiary Volume" }));
    expect(act).toHaveBeenCalledWith("c-sku", { action: "confirm" });
    expect(act).toHaveBeenCalledWith("c-dist", { action: "confirm" });
  });

  it("shows confidence and review state with words", async () => {
    renderPanel();
    const sales = await card("Primary Sales Value");
    expect(within(sales).getByText("Medium confidence")).toBeInTheDocument();
    expect(within(sales).getByText("Needs you")).toBeInTheDocument();
    expect(within(await card("Confirmed Orders")).getByText("Confirmed")).toBeInTheDocument();
  });

  it("shows the card's state as the screen knows it", async () => {
    const { context } = withCards([driverCard(DRIVER_CARD_IDS.salesValue, "confirmed")]);
    renderPanel(context);
    expect(within(await card("Primary Sales Value")).getByText("Confirmed")).toBeInTheDocument();
  });

  it("confirms the card behind a metric", async () => {
    const { act, context } = withCards();
    const { user } = renderPanel(context);
    const tertiary = await card("Tertiary Volume");
    await user.click(within(tertiary).getByRole("button", { name: "Confirm what drives Tertiary Volume" }));
    expect(act).toHaveBeenCalledWith(DRIVER_CARD_IDS.tertiaryVolume, { action: "confirm" });
  });

  it("edits: the user says what is different, then it is saved and confirmed", async () => {
    const { act, context } = withCards();
    const { user } = renderPanel(context);
    const sales = await card("Primary Sales Value");
    await user.click(within(sales).getByRole("button", { name: "Edit what drives Primary Sales Value" }));
    const box = within(sales).getByRole("textbox", { name: "What should we change?" });
    expect(within(sales).queryByRole("button", { name: /^Confirm what drives/ })).not.toBeInTheDocument();
    await user.click(within(sales).getByRole("button", { name: "Save and confirm" }));
    expect(within(sales).getByRole("alert")).toHaveTextContent("Tell us what to change");
    expect(act).not.toHaveBeenCalled();
    await user.type(box, "Price changes matter more than zone");
    await user.click(within(sales).getByRole("button", { name: "Save and confirm" }));
    expect(act).toHaveBeenCalledWith(DRIVER_CARD_IDS.salesValue, {
      action: "edit",
      proposal: "Price changes matter more than zone",
    });
    expect(within(sales).queryByRole("textbox")).not.toBeInTheDocument();
  });

  it("cancel closes the editor without saving", async () => {
    const { act, context } = withCards();
    const { user } = renderPanel(context);
    const sales = await card("Primary Sales Value");
    await user.click(within(sales).getByRole("button", { name: "Edit what drives Primary Sales Value" }));
    await user.click(within(sales).getByRole("button", { name: "Cancel" }));
    expect(within(sales).queryByRole("textbox")).not.toBeInTheDocument();
    expect(act).not.toHaveBeenCalled();
  });

  it("offers Undo and Edit once answered, and Confirm and Edit for auto-approved items", async () => {
    const { act, context } = withCards([
      driverCard(DRIVER_CARD_IDS.confirmedOrders, "confirmed"),
      driverCard(DRIVER_CARD_IDS.coils, "auto_approved"),
    ]);
    const { user } = renderPanel(context);
    const orders = await card("Confirmed Orders");
    await user.click(within(orders).getByRole("button", { name: "Undo Confirmed Orders" }));
    expect(act).toHaveBeenCalledWith(DRIVER_CARD_IDS.confirmedOrders, { action: "undo" });
    expect(within(orders).getByRole("button", { name: "Edit what drives Confirmed Orders" })).toBeInTheDocument();
    const coils = await card("Coils Scanned");
    expect(within(coils).getAllByRole("button").map((b) => b.textContent)).toEqual(["Confirm", "Edit"]);
    await user.click(within(coils).getByRole("button", { name: "Confirm what drives Coils Scanned" }));
    expect(act).toHaveBeenCalledWith(DRIVER_CARD_IDS.coils, { action: "confirm" });
  });

  it("shows only Edit (no card buttons) to reviewers who can't act on the card", async () => {
    const { context } = withCards([driverCard(DRIVER_CARD_IDS.tertiaryVolume)]);
    renderPanel({ ...context, canActOn: () => false });
    const tertiary = await card("Tertiary Volume");
    expect(within(tertiary).getAllByRole("button").map((b) => b.textContent)).toEqual(["Edit"]);
  });

  it("shows only Edit when the metric has no card, and nothing to people who can't review", async () => {
    const { context } = withCards([]);
    const { user } = renderPanel(context);
    const tertiary = await card("Tertiary Volume");
    expect(within(tertiary).getAllByRole("button").map((b) => b.textContent)).toEqual(["Edit"]);
    await user.click(within(tertiary).getByRole("button", { name: "Edit what drives Tertiary Volume" }));
    expect(screen.getByRole("button", { name: /How to explain this metric/, expanded: true })).toBeInTheDocument();
  });

  it("hides every button from people who can't review the model", async () => {
    const { context } = withCards([driverCard(DRIVER_CARD_IDS.tertiaryVolume)]);
    renderPanel({ ...context, canActOn: () => false, canReview: false });
    expect(within(await card("Tertiary Volume")).queryAllByRole("button")).toHaveLength(0);
  });

  it("filters the metrics by name", async () => {
    const { user } = renderPanel();
    await card("Tertiary Volume");
    await user.type(screen.getByRole("searchbox", { name: "Search metrics" }), "retail");
    expect(screen.getAllByRole("article").map((a) => a.getAttribute("aria-label"))).toEqual(["Active Retailers"]);
    await user.clear(screen.getByRole("searchbox", { name: "Search metrics" }));
    await user.type(screen.getByRole("searchbox", { name: "Search metrics" }), "nothing like this");
    expect(screen.getByText("No metrics match your search.")).toBeInTheDocument();
  });

  it("shows an empty state when nothing was found", async () => {
    setModelVariant("empty");
    renderPanel();
    expect(await screen.findByText("We haven't found what drives your numbers yet.")).toBeInTheDocument();
  });

  it("shows an error with Retry, and loads after Retry", async () => {
    setModelVariant("error");
    const { user } = renderPanel();
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("We couldn't load what drives your numbers.");
    setModelVariant("default");
    await user.click(within(alert).getByRole("button", { name: "Retry" }));
    expect(await card("Tertiary Volume")).toBeInTheDocument();
  });
});
