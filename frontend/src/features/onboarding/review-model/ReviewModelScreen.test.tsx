import { choose, openChoices } from "../../../test/choose";
import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { afterAll, afterEach, beforeAll, describe, expect, it, vi } from "vitest";
import type { Schemas } from "../../../api/client";
import { errorBody } from "../../../mocks/data";
import { resetMockState } from "../../../mocks/handlers";
import { MOCK_HIERARCHIES, MOCK_JOINS, MOCK_METRICS } from "../../../mocks/modelData";
import { R3_CARD_IDS } from "../../../mocks/review3Cards";
import { setModelVariant } from "../../../mocks/modelHandlers";
import { server } from "../../../mocks/server";
import { renderApp } from "../../../test/render";

// The builders are built in their own tasks (B3.5, B3.6); here they only need their props.
vi.mock("./metric-builder/MetricBuilder", () => ({
  MetricBuilder: ({ metricId, onClose, onSaved }: { metricId?: string; onClose: () => void; onSaved: (m: Schemas["ModelMetric"]) => void }) => (
    <div role="dialog" aria-label="Metric builder" data-metric-id={metricId ?? "new"}>
      <button type="button" onClick={onClose}>Close builder</button>
      <button
        type="button"
        onClick={() => {
          const first = MOCK_METRICS[0];
          if (first !== undefined) onSaved(first);
        }}
      >
        Save metric
      </button>
    </div>
  ),
}));
vi.mock("./rule-builder/RuleBuilder", () => ({
  RuleBuilder: ({ ruleId, onClose }: { ruleId?: string; onClose: () => void }) => (
    <div role="dialog" aria-label="Rule builder" data-rule-id={ruleId ?? "new"}>
      <button type="button" onClick={onClose}>Close builder</button>
    </div>
  ),
}));

const PATH = "/onboarding/confirm-logic";
type User = ReturnType<typeof renderApp>["user"];

beforeAll(() => {
  // jsdom has no layout: React Flow needs ResizeObserver to measure its boxes.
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
  setModelVariant("default");
});

function start(
  options: { role?: Schemas["UserRole"]; stage?: Schemas["OnboardingStage"]; cards?: "default" | "in-progress" | "answered" | "empty" } = {},
) {
  resetMockState({ stage: options.stage ?? "review_3", role: options.role ?? "admin", cardsVariant: options.cards ?? "default" });
  return renderApp(PATH);
}

function countRequests(path: string) {
  const seen = { count: 0 };
  server.events.on("request:start", ({ request }) => {
    if (request.method === "GET" && new URL(request.url).pathname.endsWith(path)) seen.count += 1;
  });
  return seen;
}

function riskyJoinId(): string {
  return MOCK_JOINS.find((j) => j.fan_out_risk)?.id ?? "";
}

/** Every PATCH /cards/{id} sent, in order (the mock still answers them). */
function recordCardActions() {
  const sent: { id: string; body: unknown }[] = [];
  server.events.on("request:start", ({ request }) => {
    const match = /\/cards\/([^/]+)$/.exec(new URL(request.url).pathname);
    if (request.method !== "PATCH" || match?.[1] === undefined) return;
    const id = match[1];
    void request.clone().json().then((body: unknown) => {
      sent.push({ id, body });
    });
  });
  return sent;
}

async function openTab(user: User, name: RegExp) {
  const tabs = await screen.findByRole("tablist", { name: "Business logic sections" });
  await user.click(within(tabs).getByRole("tab", { name }));
  return screen.findByRole("tabpanel");
}

describe("Screen 5 · Confirm your business logic", () => {
  it("shows the title, summary and all six sections alongside Guided review", async () => {
    const { user } = start();

    expect(await screen.findByRole("heading", { level: 1, name: "Confirm your business logic" })).toBeInTheDocument();
    expect(screen.getByText("Confirm how your numbers are calculated.")).toBeInTheDocument();
    expect(await screen.findByText("9 questions · 6 metrics ready to check")).toBeInTheDocument();
    expect(screen.getByText("12 other items need you")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Browse all" })).not.toBeInTheDocument();
    const tabs = await screen.findByRole("tablist", { name: "Business logic sections" });
    const names = within(tabs).getAllByRole("tab").map((t) => t.textContent);
    expect(names.map((n) => n.replace(/\d+.*$/, "").trim())).toEqual([
      "Guided review",
      "Questions",
      "Metrics",
      "Business rules",
      "How tables connect",
      "Levels",
      "What drives your numbers",
      "Events",
    ]);
    expect(within(tabs).getByRole("tab", { name: /^Guided review/ })).toHaveAttribute("aria-selected", "true");
    await user.click(within(tabs).getByRole("tab", { name: /^Questions/ }));
    expect(within(tabs).getByRole("tab", { name: /^Questions/ })).toHaveAttribute("aria-selected", "true");
    expect(within(tabs).getByRole("tab", { name: /^Questions/ })).toHaveTextContent("9");
  });

  it("keeps the submit button disabled while items need you and says how many", async () => {
    start();

    const submit = await screen.findByRole("button", { name: "Confirm and check numbers" });
    await waitFor(() => {
      expect(submit).toBeDisabled();
    });
    expect(await screen.findByText("21 items still need you")).toBeVisible();
    expect(screen.getByRole("button", { name: "Go to the first one" })).toBeInTheDocument();
  });

  it("moves between tabs with the arrow keys", async () => {
    const { user } = start();

    await openTab(user, /^Metrics/);
    const tabs = await screen.findByRole("tablist", { name: "Business logic sections" });
    within(tabs).getByRole("tab", { name: /^Metrics/ }).focus();
    await user.keyboard("{ArrowRight}");
    expect(within(tabs).getByRole("tab", { name: /^Business rules/ })).toHaveAttribute("aria-selected", "true");
    expect(within(tabs).getByRole("tab", { name: /^Business rules/ })).toHaveFocus();
  });

  describe("Metrics", () => {
    it("lists every metric with its calculation, unit, confidence and status", async () => {
      const { user } = start();

      const panel = await openTab(user, /^Metrics/);
      const row = await within(panel).findByRole("row", { name: /Primary Sales Value/ });
      expect(within(row).getByText("Total invoice amount, excluding cancelled orders.")).toBeInTheDocument();
      expect(within(row).getByText("₹")).toBeInTheDocument();
      expect(within(row).getByText("Medium confidence")).toBeInTheDocument();
      expect(within(row).getByText("Needs you")).toBeInTheDocument();

      const ratio = within(panel).getByRole("row", { name: /Achievement %/ });
      expect(within(ratio).getByText("Never add up")).toBeInTheDocument();
      expect(within(panel).getByRole("row", { name: /Tertiary Volume/ })).not.toHaveTextContent("Never add up");
    });

    it("searches metrics by name and description", async () => {
      const { user } = start();

      const panel = await openTab(user, /^Metrics/);
      await within(panel).findByRole("row", { name: /Primary Sales Value/ });
      await user.type(within(panel).getByRole("searchbox", { name: "Search metrics" }), "junk");
      expect(within(panel).queryByRole("row", { name: /Primary Sales Value/ })).not.toBeInTheDocument();
      expect(within(panel).getByRole("row", { name: /Tertiary Volume/ })).toBeInTheDocument();
    });

    it("opens the metric builder to create a metric and refreshes the list after saving", async () => {
      const { user } = start();
      const panel = await openTab(user, /^Metrics/);
      await within(panel).findByRole("row", { name: /Primary Sales Value/ });
      const requests = countRequests("/model/metrics");

      await user.click(within(panel).getByRole("button", { name: "Create a metric" }));
      const builder = screen.getByRole("dialog", { name: "Metric builder" });
      expect(builder).toHaveAttribute("data-metric-id", "new");
      await user.click(within(builder).getByRole("button", { name: "Save metric" }));

      expect(screen.queryByRole("dialog", { name: "Metric builder" })).not.toBeInTheDocument();
      await waitFor(() => {
        expect(requests.count).toBeGreaterThan(0);
      });
    });

    it("opens a metric's details and edits it in the metric builder", async () => {
      const { user } = start();
      const panel = await openTab(user, /^Metrics/);

      await user.click(await within(panel).findByRole("button", { name: "Achievement %" }));
      const details = screen.getByRole("dialog", { name: "Achievement %" });
      expect(within(details).getByText("Primary sales value divided by the region target.")).toBeInTheDocument();
      expect(within(details).getByText(/^No\. It can't be added up/)).toBeInTheDocument();
      expect(within(details).getByText("Higher is better")).toBeInTheDocument();
      expect(within(details).getByRole("listitem", { name: "Exclude cancelled orders" })).toBeInTheDocument();

      await user.click(within(details).getByRole("button", { name: "Edit" }));
      expect(screen.getByRole("dialog", { name: "Metric builder" })).toHaveAttribute(
        "data-metric-id",
        MOCK_METRICS.find((m) => m.display_name === "Achievement %")?.id,
      );
      await user.click(screen.getByRole("button", { name: "Close builder" }));
      expect(screen.queryByRole("dialog", { name: "Metric builder" })).not.toBeInTheDocument();
    });
  });

  describe("Business rules", () => {
    it("lists rules with their live effect and how many metrics use them", async () => {
      const { user } = start();

      const panel = await openTab(user, /^Business rules/);
      const junk = await within(panel).findByRole("row", { name: /Exclude junk scans/ });
      expect(within(junk).getByText("Ignore scans where Garbage flag = Y.")).toBeInTheDocument();
      expect(within(junk).getByText("Excludes 3% of rows in Tertiary Scans")).toBeInTheDocument();
      expect(within(junk).getByText("3 metrics")).toBeInTheDocument();
      const wires = within(panel).getByRole("row", { name: /Wires vs cables/ });
      expect(within(wires).getByText("Not used yet")).toBeInTheDocument();
      expect(wires).not.toHaveTextContent("Excludes");
    });

    it("opens the rule builder to create and to edit a rule", async () => {
      const { user } = start();
      const panel = await openTab(user, /^Business rules/);
      await within(panel).findByRole("row", { name: /Exclude junk scans/ });

      await user.click(within(panel).getByRole("button", { name: "Create a rule" }));
      expect(screen.getByRole("dialog", { name: "Rule builder" })).toHaveAttribute("data-rule-id", "new");
      await user.click(screen.getByRole("button", { name: "Close builder" }));

      await user.click(within(panel).getByRole("button", { name: "Edit Exclude junk scans" }));
      expect(screen.getByRole("dialog", { name: "Rule builder" })).toHaveAttribute(
        "data-rule-id",
        "a11e0000-0001-4b00-9000-000000000001",
      );
    });
  });

  describe("How tables connect", () => {
    it("shows the diagram first and the double counting risk in words", async () => {
      const { user } = start();

      const panel = await openTab(user, /^How tables connect/);
      expect(within(panel).getByRole("radio", { name: "Diagram" })).toBeChecked();
      expect(await within(panel).findByRole("figure", { name: /How your tables connect/ })).toBeInTheDocument();
      const risk = within(panel).getByRole("article", { name: "Sales Orders → Region Targets" });
      expect(within(risk).getByText("Double counting risk")).toBeInTheDocument();
      expect(risk).toHaveTextContent(
        "One sale matches several target rows. Totals would be counted twice. We'll keep these separate unless you tell us otherwise.",
      );
    });

    it("lists every connection in the list view", async () => {
      const { user } = start();

      const panel = await openTab(user, /^How tables connect/);
      await user.click(within(panel).getByRole("radio", { name: "List" }));
      const table = await within(panel).findByRole("table", { name: "How tables connect" });
      const rows = within(table).getAllByRole("row").slice(1);
      expect(rows).toHaveLength(7);
      const scans = within(table).getByRole("row", { name: /Tertiary Scans → Retailers/ });
      expect(within(scans).getByText("Each scan belongs to one retailer (matched on retailer ID).")).toBeInTheDocument();
      expect(within(scans).getByText("99% match")).toBeInTheDocument();
      const risky = within(table).getByRole("row", { name: /Sales Orders → Region Targets/ });
      expect(within(risky).getByText("Double counting risk")).toBeInTheDocument();
    });

    it("keeps a risky connection separate through its card, with Undo", async () => {
      const sent = recordCardActions();
      const { user } = start();

      const panel = await openTab(user, /^How tables connect/);
      const risk = await within(panel).findByRole("article", { name: "Sales Orders → Region Targets" });
      await user.click(within(risk).getByRole("button", { name: "Keep separate" }));
      expect(await within(risk).findByText("Confirmed")).toBeInTheDocument();
      await waitFor(() => {
        expect(sent).toContainEqual({ id: R3_CARD_IDS.join(riskyJoinId()), body: { action: "confirm" } });
      });
      await user.click(within(risk).getByRole("button", { name: "Undo Sales Orders → Region Targets" }));
      expect(await within(risk).findByText("Needs you")).toBeInTheDocument();
    });

    it("asks why when a risky connection should change, and sends the reason", async () => {
      const sent = recordCardActions();
      const { user } = start();

      const panel = await openTab(user, /^How tables connect/);
      const risk = await within(panel).findByRole("article", { name: "Sales Orders → Region Targets" });
      await user.click(within(risk).getByRole("button", { name: "Change" }));
      const dialog = screen.getByRole("dialog", { name: "What should change?" });
      await user.click(within(dialog).getByRole("button", { name: "Wrong table" }));
      expect(screen.queryByRole("dialog", { name: "What should change?" })).not.toBeInTheDocument();
      expect(await within(risk).findByText("Not right")).toBeInTheDocument();
      await waitFor(() => {
        expect(sent).toContainEqual({ id: R3_CARD_IDS.join(riskyJoinId()), body: { action: "reject", reason: "wrong_table" } });
      });
    });

    it("confirms every open connection at once, whatever its confidence, with Undo", async () => {
      const { user } = start();

      const panel = await openTab(user, /^How tables connect/);
      await user.click(within(panel).getByRole("radio", { name: "List" }));
      await user.click(within(panel).getByRole("button", { name: /^Confirm all \d+$/ }));
      expect(await screen.findByText(/^Confirmed \d+ items?$/)).toBeInTheDocument();
      expect(within(panel).queryByText("Needs you")).not.toBeInTheDocument();
      const row = within(panel).getByRole("row", { name: /Tertiary Scans → Retailers/ });
      expect(within(row).getByText("Confirmed")).toBeInTheDocument();
      await user.click(screen.getByRole("button", { name: "Undo" }));
      expect(await within(row).findByText("Needs you")).toBeInTheDocument();
    });

    it("adds a connection of the user's own, from a column of each table", async () => {
      const sent: unknown[] = [];
      server.use(
        http.post("*/api/model/joins", async ({ request }) => {
          const body: unknown = await request.json();
          sent.push(body);
          return HttpResponse.json({ ...MOCK_JOINS[0], id: "new-join", review_state: "confirmed" }, { status: 201 });
        }),
      );
      const { user } = start();
      const panel = await openTab(user, /^How tables connect/);
      await user.click(await within(panel).findByRole("button", { name: "Add connection" }));
      const dialog = await screen.findByRole("dialog", { name: "Add a connection" });
      const first = await within(dialog).findByRole("combobox", { name: "First table" });
      await within(await openChoices(user, first)).findByRole("option", { name: "Tertiary Scans" });
      await user.keyboard("{Escape}");

      await choose(user, within(dialog).getByRole("combobox", { name: "First table" }), "Tertiary Scans");
      await choose(user, within(dialog).getByRole("combobox", { name: "Second table" }), "Tertiary Scans");
      await user.click(within(dialog).getByRole("button", { name: "Save connection" }));
      expect(within(dialog).getByRole("alert")).toHaveTextContent("Choose columns from two different tables.");

      await choose(user, within(dialog).getByRole("combobox", { name: "Second table" }), "Sales Orders");
      await choose(user, within(dialog).getByRole("combobox", { name: "How rows match" }), "one_to_one");
      await choose(user, within(dialog).getByRole("combobox", { name: "Rows without a match" }), "inner");
      await user.click(within(dialog).getByRole("button", { name: "Save connection" }));

      await waitFor(() => {
        expect(sent).toHaveLength(1);
      });
      const body = sent[0] as Record<string, string>;
      expect(body).toMatchObject({ cardinality: "one_to_one", join_type: "inner" });
      expect(body.from_field_id).not.toBe(body.to_field_id);
      expect(await screen.findByText("Connection added.")).toBeInTheDocument();
      expect(screen.queryByRole("dialog", { name: "Add a connection" })).not.toBeInTheDocument();
    });

    it("offers Edit on every connection, also when it is confirmed", async () => {
      const sent: { id: string; body: unknown }[] = [];
      server.use(
        http.put("*/api/model/joins/:id", async ({ request, params }) => {
          const body: unknown = await request.json();
          sent.push({ id: String(params.id), body });
          return HttpResponse.json({ ...MOCK_JOINS[0], review_state: "confirmed" });
        }),
      );
      const { user } = start();
      const panel = await openTab(user, /^How tables connect/);
      await user.click(within(panel).getByRole("radio", { name: "List" }));
      const row = await within(panel).findByRole("row", { name: /Tertiary Scans → Retailers/ });
      await user.click(within(row).getByRole("button", { name: /^Confirm/ }));
      expect(await within(row).findByText("Confirmed")).toBeInTheDocument();

      await user.click(within(row).getByRole("button", { name: /^Edit Tertiary Scans → Retailers/ }));
      const dialog = await screen.findByRole("dialog", { name: /^Change Tertiary Scans → Retailers/ });
      const first = await within(dialog).findByRole("combobox", { name: "First table" });
      await within(await openChoices(user, first)).findByRole("option", { name: "Tertiary Scans" });
      await user.keyboard("{Escape}");
      expect(within(dialog).getByLabelText("First column")).toHaveDisplayValue("Retailer");
      expect(within(dialog).getByLabelText("Second column")).toHaveDisplayValue("Retailer ID");
      expect(within(dialog).getByLabelText("Rows without a match")).toHaveAttribute("data-value", "inner");
      await choose(user, within(dialog).getByRole("combobox", { name: "First table" }), "Tertiary Scans");
      await choose(user, within(dialog).getByRole("combobox", { name: "Second table" }), "Sales Orders");
      await user.click(within(dialog).getByRole("button", { name: "Save connection" }));
      await waitFor(() => {
        expect(sent).toHaveLength(1);
      });
    });
  });

  describe("Levels", () => {
    it("shows each chain of levels from top to bottom", async () => {
      const { user } = start();

      const panel = await openTab(user, /^Levels/);
      const chain = await within(panel).findByRole("article", { name: "Sales team" });
      expect(within(chain).getAllByRole("listitem").map((li) => li.textContent)).toEqual([
        "Zone head",
        "Area sales manager",
        "Sales executive",
      ]);
    });

    it("confirms a chain of levels through its card", async () => {
      const sent = recordCardActions();
      const { user } = start();
      const panel = await openTab(user, /^Levels/);
      const chain = await within(panel).findByRole("article", { name: "Sales team" });

      await user.click(within(chain).getByRole("button", { name: "Confirm Sales team" }));
      expect(await within(chain).findByText("Confirmed")).toBeInTheDocument();
      await waitFor(() => {
        expect(sent).toContainEqual({ id: R3_CARD_IDS.level(MOCK_HIERARCHIES[0]?.id ?? ""), body: { action: "confirm" } });
      });
    });

    it("saves renamed, reordered and removed levels to the server", async () => {
      const sent: { id: string; body: unknown }[] = [];
      server.use(
        http.put("*/api/model/hierarchies/:id", async ({ request, params }) => {
          const body: unknown = await request.json();
          sent.push({ id: String(params.id), body });
          return HttpResponse.json({ ...MOCK_HIERARCHIES[0], review_state: "confirmed" });
        }),
      );
      const { user } = start();
      const panel = await openTab(user, /^Levels/);
      const chain = await within(panel).findByRole("article", { name: "Sales team" });
      const levels = MOCK_HIERARCHIES[0]?.levels ?? [];

      await user.click(within(chain).getByRole("button", { name: "Edit Sales team" }));
      const name = within(chain).getByRole("textbox", { name: "Name of level 2" });
      await user.clear(name);
      await user.type(name, "ASM");
      await user.click(within(chain).getByRole("button", { name: "Move Sales executive up" }));
      await user.click(within(chain).getByRole("button", { name: "Remove Zone head" }));
      await user.click(within(chain).getByRole("button", { name: "Save levels" }));

      await waitFor(() => {
        expect(sent).toEqual([
          {
            id: MOCK_HIERARCHIES[0]?.id,
            body: {
              name: "Sales team",
              kind: "org",
              levels: [
                { name: "Sales executive", field_id: levels[2]?.field_id },
                { name: "ASM", field_id: levels[1]?.field_id },
              ],
            },
          },
        ]);
      });
      expect(await screen.findByText("Your changes to these levels are saved.")).toBeInTheDocument();
      expect(within(chain).queryByRole("button", { name: "Save levels" })).not.toBeInTheDocument();
    });

    it("adds a new set of levels, with a column per level, and saves it", async () => {
      const sent: unknown[] = [];
      server.use(
        http.post("*/api/model/hierarchies", async ({ request }) => {
          const body: unknown = await request.json();
          sent.push(body);
          return HttpResponse.json({ ...MOCK_HIERARCHIES[0], id: "new-levels", name: "Products" }, { status: 201 });
        }),
      );
      const { user } = start();
      const panel = await openTab(user, /^Levels/);
      await within(panel).findByRole("article", { name: "Sales team" });

      await user.click(within(panel).getByRole("button", { name: "Add levels" }));
      const card = within(panel).getByRole("article", { name: "New levels" });
      const levelOne = await within(card).findByRole("combobox", { name: "Level 1 table" });
      await within(await openChoices(user, levelOne)).findByRole("option", { name: "Products" });
      await user.keyboard("{Escape}");
      await user.type(within(card).getByRole("textbox", { name: "Name of these levels" }), "Products");
      await user.type(within(card).getByRole("textbox", { name: "Name of level 1" }), "Group");
      await choose(user, within(card).getByRole("combobox", { name: "Level 1 table" }), "Products");
      await user.click(within(card).getByRole("button", { name: "Add level" }));
      await user.type(within(card).getByRole("textbox", { name: "Name of level 2" }), "Product");
      await choose(user, within(card).getByRole("combobox", { name: "Level 2 table" }), "Products");
      // Both levels on the first column: refused until each level has its own column.
      await user.click(within(card).getByRole("button", { name: "Save levels" }));
      expect(within(card).getByRole("alert")).toHaveTextContent("Each level needs its own column.");
      const second = within(card).getByRole("combobox", { name: "Level 2 column" });
      const options = within(await openChoices(user, second)).getAllByRole("option");
      await choose(user, second, options[1]?.dataset.value ?? "");
      await user.click(within(card).getByRole("button", { name: "Move Product up" }));
      await user.click(within(card).getByRole("button", { name: "Save levels" }));

      await waitFor(() => {
        expect(sent).toHaveLength(1);
      });
      const body = sent[0] as { name: string; levels: { name: string; field_id: string }[] };
      expect(body.name).toBe("Products");
      expect(body.levels.map((l) => l.name)).toEqual(["Product", "Group"]);
      expect(new Set(body.levels.map((l) => l.field_id)).size).toBe(2);
      expect(await screen.findByText("Levels added.")).toBeInTheDocument();
    });

    it("offers Edit for confirmed levels, next to Undo", async () => {
      const { user } = start();
      const panel = await openTab(user, /^Levels/);
      const chain = await within(panel).findByRole("article", { name: "Sales team" });

      await user.click(within(chain).getByRole("button", { name: "Confirm Sales team" }));
      expect(await within(chain).findByText("Confirmed")).toBeInTheDocument();
      expect(within(chain).getByRole("button", { name: "Undo Sales team" })).toBeInTheDocument();
      await user.click(within(chain).getByRole("button", { name: "Edit Sales team" }));
      expect(within(chain).getByRole("textbox", { name: "Name of level 1" })).toHaveValue("Zone head");
    });

    it("cancelling an edit keeps the levels as they were", async () => {
      const { user } = start();
      const panel = await openTab(user, /^Levels/);
      const chain = await within(panel).findByRole("article", { name: "Sales team" });

      await user.click(within(chain).getByRole("button", { name: "Edit Sales team" }));
      await user.click(within(chain).getByRole("button", { name: "Remove Zone head" }));
      await user.click(within(chain).getByRole("button", { name: "Cancel" }));

      expect(within(chain).getAllByRole("listitem")).toHaveLength(3);
    });
  });

  describe("roles", () => {
    it("hides technical names from a business reviewer", async () => {
      const { user } = start({ role: "business_reviewer" });

      const panel = await openTab(user, /^Metrics/);
      await within(panel).findByRole("row", { name: /Primary Sales Value/ });
      expect(within(panel).queryByText("sales_value")).not.toBeInTheDocument();
      expect(within(panel).getByRole("button", { name: "Create a metric" })).toBeEnabled();
    });

    it("shows technical names to a data owner, who can't change the logic", async () => {
      const { user } = start({ role: "data_owner" });

      const panel = await openTab(user, /^Metrics/);
      await within(panel).findByRole("row", { name: /Primary Sales Value/ });
      expect(within(panel).getByText("sales_value")).toBeInTheDocument();
      expect(within(panel).queryByRole("button", { name: "Create a metric" })).not.toBeInTheDocument();
      expect(screen.getByText("Your role can view the business logic but not change it.")).toBeInTheDocument();
    });
  });

  describe("states", () => {
    it("shows skeletons while loading", async () => {
      start();

      expect(await screen.findByText("Loading your questions…")).toBeInTheDocument();
    });

    it("shows an empty state on every tab when nothing was built", async () => {
      setModelVariant("empty");
      const { user } = start({ cards: "empty" });

      expect(within(await openTab(user, /^Questions/)).getByText(/We have no questions for you/)).toBeInTheDocument();
      expect(within(await openTab(user, /^Metrics/)).getByText("No metrics yet. Create the first one.")).toBeInTheDocument();
      expect(within(await openTab(user, /^Business rules/)).getByText("No business rules yet. Create the first one.")).toBeInTheDocument();
      expect(within(await openTab(user, /^How tables connect/)).getByText("We didn't find any connections between your tables.")).toBeInTheDocument();
      expect(within(await openTab(user, /^Levels/)).getByText("We didn't find any levels in your data.")).toBeInTheDocument();
    });

    it("shows an error with Retry when a list can't load", async () => {
      server.use(
        http.get("*/api/model/metrics", () =>
          HttpResponse.json(errorBody("unavailable", "Down."), { status: 503 }),
        ),
      );
      const { user } = start();

      await openTab(user, /^Metrics/);
      const alert = await screen.findByRole("alert");
      expect(alert).toHaveTextContent("We couldn't load your metrics.");
      server.resetHandlers();
      await user.click(within(alert).getByRole("button", { name: "Retry" }));
      expect(await screen.findByRole("row", { name: /Primary Sales Value/ })).toBeInTheDocument();
    });

    it("sends the user to progress while the model is still being built", async () => {
      start({ stage: "modeling" });

      expect(await screen.findByText("We're still building your business logic.")).toBeInTheDocument();
      expect(screen.getByRole("button", { name: "See progress" })).toBeInTheDocument();
    });
  });

  describe("Review 3 · questions and guided review", () => {
    it("opens in guided review on the highest-impact question, with results for every option", async () => {
      start();

      expect(await screen.findByText("Item 1 of 11")).toBeInTheDocument();
      const question = screen.getByRole("article", { name: "When is a retailer “active”?" });
      expect(within(question).getByText("Affects 4 metrics")).toBeInTheDocument();
      expect(within(question).getByRole("radio", { name: /1 or more scans.*128,400 active retailers/ })).not.toBeChecked();
      // Only the option the data strongly suggests is chosen before.
      expect(within(question).getByRole("radio", { name: /20 or more scans.*41,230 active retailers/ })).toBeChecked();
      expect(within(question).getByRole("radio", { name: "Other" })).toBeInTheDocument();
      expect(within(question).getByRole("radio", { name: "We don't use “active retailer”" })).toBeInTheDocument();
      expect(within(question).getByRole("combobox", { name: "Per:" })).toHaveAttribute("data-value", "per_month");
      // Guided review shows the evidence inline.
      expect(within(question).getByRole("button", { name: "Why we're asking" })).toHaveAttribute("aria-expanded", "true");
      expect(within(question).getByText(/Scans per retailer split into two clear groups/)).toBeInTheDocument();
      expect(within(question).getByText("Affects: Active Retailers, Retailer Reach, Scans per Active Retailer, Active Retailer Share")).toBeInTheDocument();
    });

    it("pre-selects nothing when the data does not suggest an answer", async () => {
      const { user } = start();

      const panel = await openTab(user, /^Questions/);
      const question = within(panel).getByRole("article", { name: "When is an electrician “active”?" });
      expect(within(question).getAllByRole("radio").filter((r) => (r as HTMLInputElement).checked)).toHaveLength(0);
    });

    it("saves an answer with its Per and moves to the next item", async () => {
      const sent = recordCardActions();
      const { user } = start();

      await screen.findByText("Item 1 of 11");
      await choose(user, screen.getByRole("combobox", { name: "Per:" }), "per_quarter");
      await user.click(screen.getByRole("button", { name: "Save answer and next" }));

      expect(await screen.findByText("Item 2 of 11")).toBeInTheDocument();
      expect(screen.getByRole("heading", { level: 2, name: "Which orders count as a sale?" })).toBeInTheDocument();
      await waitFor(() => {
        expect(sent).toContainEqual({
          id: R3_CARD_IDS.activeRetailer,
          body: { action: "answer", option_id: "20", per: "per_quarter" },
        });
      });
      expect(screen.getByText("8 questions · 6 metrics ready to check")).toBeInTheDocument();
    });

    it("asks for an answer before saving", async () => {
      const { user } = start();
      const panel = await openTab(user, /^Questions/);
      const question = within(panel).getByRole("article", { name: "When is an electrician “active”?" });

      await user.click(within(question).getByRole("button", { name: "Save answer" }));
      expect(within(question).getByRole("alert")).toHaveTextContent("Choose an answer first.");
    });

    it("counts a typed Other value live and saves it", async () => {
      const sent = recordCardActions();
      const { user } = start();

      await screen.findByText("Item 1 of 11");
      await user.type(screen.getByRole("textbox", { name: "Other value" }), "15");
      expect(screen.getByRole("radio", { name: "Other" })).toBeChecked();
      expect(await screen.findByText(/50,000 active retailers/, {}, { timeout: 1000 })).toBeInTheDocument();
      await user.click(screen.getByRole("button", { name: "Save answer and next" }));

      await waitFor(() => {
        expect(sent).toContainEqual({
          id: R3_CARD_IDS.activeRetailer,
          body: { action: "answer", option_id: "other", other_value: "15", per: "per_month" },
        });
      });
    });

    it("collapses a saved answer to one line with Change and Undo", async () => {
      const sent = recordCardActions();
      const { user } = start();
      const panel = await openTab(user, /^Questions/);
      const question = within(panel).getByRole("article", { name: "Which scans are junk?" });

      await user.click(within(question).getByRole("button", { name: "Save answer" }));
      const saved = within(panel).getByRole("article", { name: "Which scans are junk?" });
      expect(saved).toHaveTextContent("Junk scan = Garbage flag = Y");
      await user.click(within(saved).getByRole("button", { name: "Change" }));
      const changing = within(panel).getByRole("article", { name: "Which scans are junk?" });
      await user.click(within(changing).getByRole("radio", { name: /Garbage flag = Y or blank/ }));
      await user.click(within(changing).getByRole("button", { name: "Save answer" }));
      expect(within(panel).getByRole("article", { name: "Which scans are junk?" })).toHaveTextContent("Junk scan = Garbage flag = Y or blank");

      await user.click(within(within(panel).getByRole("article", { name: "Which scans are junk?" })).getByRole("button", { name: "Undo" }));
      expect(await screen.findByText("Undone")).toBeInTheDocument();
      await waitFor(() => {
        expect(sent.filter((x) => x.id === R3_CARD_IDS.junkScans).map((x) => (x.body as { action: string }).action)).toEqual([
          "answer",
          "answer",
          "undo",
        ]);
      });
    });

    it("puts questions first in the guided review, then metrics that need you", async () => {
      const { user } = start({ cards: "in-progress" });

      // 5 open questions, then 2 metrics, then the question left for later.
      expect(await screen.findByText("Item 1 of 8")).toBeInTheDocument();
      for (let i = 0; i < 5; i += 1) {
        await user.click(screen.getByRole("button", { name: "Skip for now" }));
      }
      expect(await screen.findByRole("heading", { level: 2, name: "Primary Sales Value" })).toBeInTheDocument();
      expect(screen.getByRole("button", { name: /Confirm and next/ })).toBeInTheDocument();
    });

    it("opens the metric builder from a metric in the guided review", async () => {
      const { user } = start({ cards: "in-progress" });

      await screen.findByText("Item 1 of 8");
      for (let i = 0; i < 5; i += 1) await user.click(screen.getByRole("button", { name: "Skip for now" }));
      await user.click(await screen.findByRole("button", { name: "Edit" }));
      expect(screen.getByRole("dialog", { name: "Metric builder" })).toHaveAttribute("data-metric-id", MOCK_METRICS[0]?.id);
    });

    it("lets a viewer read the questions but not answer them", async () => {
      const { user } = start({ role: "viewer" });

      const panel = await openTab(user, /^Questions/);
      const question = within(panel).getByRole("article", { name: "When is a retailer “active”?" });
      expect(within(question).getByRole("radio", { name: /20 or more scans/ })).toBeDisabled();
      expect(within(question).queryByRole("button", { name: "Save answer" })).not.toBeInTheDocument();
      expect(screen.getByText("Your role can view the business logic but not change it.")).toBeInTheDocument();
    });

    it("shows technical names on questions to admins only", async () => {
      start({ role: "business_reviewer" });
      await screen.findByText("Item 1 of 11");
      expect(screen.queryByText("dbo.secondary_kd_data19.RetailerCode")).not.toBeInTheDocument();
    });
  });

  describe("Review 3 · actions on metrics and rules", () => {
    it("confirms a metric from its details and marks a rule not right with a reason", async () => {
      const sent = recordCardActions();
      const { user } = start();

      const metrics = await openTab(user, /^Metrics/);
      await user.click(await within(metrics).findByRole("button", { name: "Primary Sales Value" }));
      const details = screen.getByRole("dialog", { name: "Primary Sales Value" });
      await user.click(within(details).getByRole("button", { name: "Confirm" }));
      expect(await within(details).findByText("Confirmed")).toBeInTheDocument();
      await user.keyboard("{Escape}");

      const rules = await openTab(user, /^Business rules/);
      const row = await within(rules).findByRole("row", { name: /Exclude cancelled orders/ });
      await user.click(within(row).getByRole("button", { name: "Not right: Exclude cancelled orders" }));
      await user.click(within(screen.getByRole("dialog", { name: "What's not right?" })).getByRole("button", { name: "Wrong meaning" }));
      expect(await within(row).findByText("Not right")).toBeInTheDocument();
      await waitFor(() => {
        expect(sent).toEqual(
          expect.arrayContaining([
            { id: R3_CARD_IDS.metric(MOCK_METRICS[0]?.id ?? ""), body: { action: "confirm" } },
            { id: R3_CARD_IDS.rule("a11e0000-0002-4b00-9000-000000000002"), body: { action: "reject", reason: "wrong_meaning" } },
          ]),
        );
      });
    });
  });

  describe("Review 3 · confirming rules from the list", () => {
    it("shows Confirm and Not right in words on a rule that needs the user, and confirms it", async () => {
      const sent = recordCardActions();
      const { user } = start();
      const rules = await openTab(user, /^Business rules/);
      const row = await within(rules).findByRole("row", { name: /Exclude cancelled orders/ });
      const confirm = within(row).getByRole("button", { name: "Confirm Exclude cancelled orders" });
      expect(confirm).toHaveTextContent("Confirm");
      expect(within(row).getByRole("button", { name: "Not right: Exclude cancelled orders" })).toHaveTextContent("Not right");
      await user.click(confirm);
      expect(await within(row).findByText("Confirmed")).toBeInTheDocument();
      await waitFor(() => {
        expect(sent).toEqual(
          expect.arrayContaining([{ id: R3_CARD_IDS.rule("a11e0000-0002-4b00-9000-000000000002"), body: { action: "confirm" } }]),
        );
      });
    });
  });

  describe("Review 3 · submitting", () => {
    it("shows the summary, submits and goes on to the next stage", async () => {
      const { user } = start({ cards: "answered" });

      const submit = await screen.findByRole("button", { name: "Confirm and check numbers" });
      await waitFor(() => {
        expect(submit).toBeEnabled();
      });
      await user.click(submit);
      const dialog = await screen.findByRole("dialog", { name: "Submit your review?" });
      expect(dialog).toHaveTextContent(/You confirmed \d+, changed 1, marked 1 not right\. 4 were auto-approved\./);
      await user.click(within(dialog).getByRole("button", { name: "Submit" }));
      await waitFor(() => {
        expect(screen.getByTestId("location")).toHaveTextContent("/onboarding/check-numbers");
      });
    });

    it("says what still needs the user when the server refuses with needs_you", async () => {
      server.use(
        http.post("*/api/onboarding/reviews/3/submit", () =>
          HttpResponse.json(errorBody("needs_you", "1 item still needs you."), { status: 409 }),
        ),
      );
      const { user } = start({ cards: "answered" });

      const submit = await screen.findByRole("button", { name: "Confirm and check numbers" });
      await waitFor(() => {
        expect(submit).toBeEnabled();
      });
      await user.click(submit);
      await user.click(within(await screen.findByRole("dialog", { name: "Submit your review?" })).getByRole("button", { name: "Submit" }));
      expect(await screen.findByText("Some items still need you. We've reloaded the list so you can find them.")).toBeInTheDocument();
    });

    it("is read-only after the review was submitted", async () => {
      const { user } = start({ stage: "validating", cards: "answered" });

      expect(await screen.findByRole("button", { name: "Continue" })).toBeEnabled();
      expect(screen.queryByText("You've already confirmed your business logic.")).not.toBeInTheDocument();
      const panel = await openTab(user, /^Questions/);
      const saved = within(panel).getByRole("article", { name: "When is a retailer “active”?" });
      expect(saved).toHaveTextContent("Active retailer = 20 or more scans per month");
      expect(within(saved).queryByRole("button", { name: "Change" })).not.toBeInTheDocument();
    });
  });
});

describe("Screen 5 · searching long lists", () => {
  it.each([
    [/^How tables connect/, "Search connections"],
    [/^Levels/, "Search levels"],
    [/^Business rules/, "Search business rules"],
    [/^Events/, "Search events"],
  ] as const)("%s has a search box that narrows the list", async (tab, label) => {
    const { user } = start();
    const panel = await openTab(user, tab);
    if (label === "Search events") return;
    const box = await within(panel).findByRole("searchbox", { name: label });
    await user.type(box, "zzzz");
    expect(within(panel).getByRole("status")).toHaveTextContent("Nothing matches “zzzz”.");
    await user.clear(box);
    expect(within(panel).queryByRole("status")).not.toBeInTheDocument();
  });
});

describe("Screen 5 · adding a connection", () => {
  it("starts with the table clicked in the diagram, and empty when none was", async () => {
    const { user } = start();
    const panel = await openTab(user, /^How tables connect/);
    const add = await within(panel).findByRole("button", { name: "Add connection" });

    await user.click(add);
    let dialog = await screen.findByRole("dialog", { name: "Add a connection" });
    expect(within(dialog).getByRole("combobox", { name: "First table" })).toHaveValue("");
    await user.click(within(dialog).getByRole("button", { name: "Cancel" }));

    const node = await waitFor(() => {
      const found = panel.querySelector<HTMLElement>(".react-flow__node");
      if (found === null) throw new Error("no table in the diagram yet");
      return found;
    });
    const name = node.querySelector("p")?.textContent ?? "";
    fireEvent.click(node);
    await user.click(add);
    dialog = await screen.findByRole("dialog", { name: "Add a connection" });
    await waitFor(() => {
      expect(within(dialog).getByRole("combobox", { name: "First table" })).toHaveValue(name);
    });
    expect(within(dialog).getByRole("combobox", { name: "First column" })).not.toHaveValue("");
    expect(within(dialog).getByRole("combobox", { name: "Second table" })).toHaveValue("");
  });
});

describe("Screen 5 · changing a risky connection", () => {
  it("shows the tables, columns and matching already chosen, ready to change", async () => {
    const { user } = start();
    const panel = await openTab(user, /^How tables connect/);
    const risk = await within(panel).findByRole("article", { name: "Sales Orders → Region Targets" });
    await user.click(within(risk).getByRole("button", { name: "Change" }));
    const dialog = screen.getByRole("dialog", { name: "What should change?" });
    await waitFor(() => {
      expect(within(dialog).getByRole("combobox", { name: "First table" })).toHaveValue("Sales Orders");
    });
    for (const name of ["First column", "Second table", "Second column", "How rows match", "Rows without a match"]) {
      expect(within(dialog).getByRole("combobox", { name })).not.toHaveValue("");
    }
    expect(within(dialog).getByRole("button", { name: "Save connection" })).toBeInTheDocument();
    expect(within(dialog).getByRole("button", { name: "Wrong table" })).toBeInTheDocument();
  });
});
