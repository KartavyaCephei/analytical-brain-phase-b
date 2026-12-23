import { choose } from "../../../test/choose";
import { screen, waitFor, within } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";
import type { Schemas } from "../../../api/client";
import { WIDE_TABLE, WIDE_TABLE_COLUMNS, mockTableByName, toCatalogTable } from "../../../mocks/data";
import { mockState, resetMockState } from "../../../mocks/handlers";
import { server } from "../../../mocks/server";
import { renderApp } from "../../../test/render";

const PATH = "/onboarding/choose-data";
type User = ReturnType<typeof renderApp>["user"];

function start(stage: Schemas["OnboardingStage"] = "review_1") {
  resetMockState({ stage });
  return renderApp(PATH);
}

/** Every API request the screen makes, in order ("PATCH /catalog/selection", ...). */
function recordRequests() {
  const seen: { method: string; url: URL; body: Promise<unknown> }[] = [];
  server.events.on("request:start", ({ request }) => {
    const copy = request.clone();
    seen.push({
      method: request.method,
      url: new URL(request.url),
      body: copy.text().then((text) => (text === "" ? null : (JSON.parse(text) as unknown))),
    });
  });
  return seen;
}

const saves = (seen: ReturnType<typeof recordRequests>) =>
  seen.filter((r) => r.method === "PATCH" && r.url.pathname.endsWith("/catalog/selection"));

const tick = (name: string) => screen.getByRole("checkbox", { name: `Use ${name}` });
const rowOf = (name: string) => {
  const row = tick(name).closest("tr");
  if (row === null) throw new Error(`No row for ${name}`);
  return row;
};

async function loaded() {
  return screen.findByRole("checkbox", { name: "Use pri_sales19" });
}

async function chooseView(user: User, label: string) {
  await choose(user, screen.getByLabelText("View"), label);
}

describe("Screen 3 · Choose your data", () => {
  it("waits for the scan to find tables, then shows them without a reload", async () => {
    resetMockState({ stage: "review_1" });
    let calls = 0;
    server.use(
      http.get("*/catalog/tables", () => {
        calls += 1;
        if (calls > 2) return undefined;
        const empty: Schemas["CatalogTablePage"] = {
          items: [], total: 0, offset: 0, limit: 50, groups: [], selected_count: 0, tables_found: 0,
        };
        return HttpResponse.json(empty);
      }),
    );
    renderApp(PATH);

    expect(await screen.findByText("Looking for your tables…")).toBeInTheDocument();
    expect(screen.queryByText(/We found 0 tables/)).not.toBeInTheDocument();
    expect(await screen.findByRole("checkbox", { name: "Use pri_sales19" }, { timeout: 10000 })).toBeInTheDocument();
    expect(await screen.findByText("We found 146 tables. We've selected 74 that look useful.")).toBeInTheDocument();
  }, 20000);

  it("shows what we found and what we selected, with the recommended view first", async () => {
    start();

    expect(await screen.findByRole("heading", { level: 1, name: "Choose your data" })).toBeInTheDocument();
    expect(await screen.findByText("We found 146 tables. We've selected 74 that look useful.")).toBeInTheDocument();
    expect(screen.queryByText("Backups, test copies and empty tables are not selected.")).not.toBeInTheDocument();
    await loaded();

    expect(screen.getByLabelText("View")).toHaveAttribute("data-value", "recommended");
    expect(screen.queryByLabelText("Grouped by")).not.toBeInTheDocument();
    expect(screen.getByText("74 of 146 selected")).toBeInTheDocument();
    // Backups are not in the recommended view.
    expect(screen.queryByRole("checkbox", { name: "Use sales_orders_bkp" })).not.toBeInTheDocument();
  });

  it("shows skeletons while the tables load, never a blank page", async () => {
    start();

    expect(await screen.findByText("Loading your tables…")).toBeInTheDocument();
    await loaded();
    expect(screen.queryByText("Loading your tables…")).not.toBeInTheDocument();
  });

  it("shows all recommended tables without section headers", async () => {
    start();
    await loaded();

    const table = screen.getByRole("table", { name: "Tables" });
    expect(within(table).getAllByRole("row")).toHaveLength(75);
    expect(table.querySelector("tbody th")).toBeNull();
    expect(screen.getByRole("checkbox", { name: "Select all tables in this view" })).toBeChecked();
  });

  it("opens columns from the keyboard and returns focus on Escape", async () => {
    const { user } = start();
    await loaded();

    const trigger = screen.getByRole("button", { name: "Show columns of pri_sales19" });
    trigger.focus();
    await user.keyboard("{Enter}");
    expect(trigger).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByLabelText("Close columns")).toHaveFocus();
    await user.keyboard("{Escape}");
    expect(trigger).toHaveAttribute("aria-expanded", "false");
    expect(trigger).toHaveFocus();
  });

  it("gives every table a reason, with rows and last update formatted", async () => {
    const { user } = start();
    await loaded();
    await chooseView(user, "All");
    await screen.findByRole("checkbox", { name: "Use exec_view_prefs" });

    const main = rowOf("pri_sales19");
    expect(within(main).getByText("Main sales data")).toBeInTheDocument();
    expect(within(main).getByText(new Intl.NumberFormat().format(967_030))).toBeInTheDocument();
    expect(within(main).getByText("2 days ago")).toBeInTheDocument();

    const tiny = rowOf("exec_view_prefs");
    expect(within(tiny).getByText("Too small to be useful")).toBeInTheDocument();
    expect(within(tiny).getByText("—")).toBeInTheDocument();
    expect(tick("exec_view_prefs")).not.toBeChecked();

    for (const box of screen.getAllByRole("checkbox", { name: /^Use (?!column)/ })) {
      const row = box.closest("tr");
      expect(row?.querySelector("[data-reason]")?.textContent.trim()).not.toBe("");
    }
  });

  it("lists backups and test copies directly in the All view", async () => {
    const { user } = start();
    await loaded();
    await chooseView(user, "All");

    expect(await screen.findByRole("checkbox", { name: "Use sales_orders_bkp" })).not.toBeChecked();
    expect(tick("event_master_testing")).not.toBeChecked();

    expect(within(rowOf("sales_orders_bkp")).getByText("Backup of sales_orders")).toBeInTheDocument();
    expect(within(rowOf("event_master_testing")).getByText("Test copy")).toBeInTheDocument();
    expect(screen.getAllByRole("row")).toHaveLength(147);
  });

  it("keeps schema names visible on individual tables", async () => {
    start();
    await loaded();
    for (const name of ["pri_sales19", "secondary_kd_data19"]) {
      expect(within(rowOf(name)).getByText(mockTableByName(name).schema_name)).toBeInTheDocument();
    }
  });

  it("searches tables and columns after a short pause, without a request per key", async () => {
    const seen = recordRequests();
    const { user } = start();
    await loaded();

    await user.type(screen.getByLabelText("Search tables and columns"), "scan");

    expect(await screen.findByRole("checkbox", { name: "Use sec_kd_scan_tbl" })).toBeInTheDocument();
    await waitFor(() => {
      expect(screen.queryByRole("checkbox", { name: "Use retailers" })).not.toBeInTheDocument();
    });
    const searches = seen.filter((r) => r.url.pathname.endsWith("/catalog/tables") && r.url.searchParams.has("q"));
    expect(searches.map((r) => r.url.searchParams.get("q"))).toEqual(["scan"]);
  });

  it("explains when nothing matches the search, with a way back", async () => {
    const { user } = start();
    await loaded();

    await user.type(screen.getByLabelText("Search tables and columns"), "zzzz_nothing");

    expect(await screen.findByText("No tables match “zzzz_nothing”.")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Clear search" }));
    expect(await screen.findByRole("checkbox", { name: "Use pri_sales19" })).toBeInTheDocument();
    expect(screen.getByLabelText("Search tables and columns")).toHaveValue("");
  });

  it("explains an empty view", async () => {
    const { user } = start();
    await loaded();
    await chooseView(user, "Duplicates");
    expect(await screen.findByRole("checkbox", { name: "Use sales_orders_v2" })).toBeInTheDocument();

    server.use(
      http.get("*/api/catalog/tables", () =>
        HttpResponse.json({
          total: 0, offset: 0, limit: 500, items: [], groups: [], selected_count: 74, tables_found: 146,
        } satisfies Schemas["CatalogTablePage"]),
      ),
    );
    await chooseView(user, "Empty");

    expect(await screen.findByText("No tables in this view.")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Show all tables" }));
    expect(screen.getByLabelText("View")).toHaveAttribute("data-value", "all");
  });

  it("saves a tick straight away and updates the counts", async () => {
    const seen = recordRequests();
    const { user } = start();
    await loaded();

    await user.click(tick("pri_sales19"));

    expect(tick("pri_sales19")).not.toBeChecked();
    expect(screen.getByText("73 of 146 selected")).toBeInTheDocument();
    expect(screen.getByRole("checkbox", { name: "Select all tables in this view" })).toBePartiallyChecked();
    expect(await screen.findByText("Saved")).toBeInTheDocument();
    expect(await screen.findByText("All changes saved")).toBeInTheDocument();

    const [save] = saves(seen);
    expect(await save?.body).toEqual({
      tables: [{ table_id: mockTableByName("pri_sales19").id, selected: false }],
      columns: [],
    });
    expect(mockState.tableTicks.get(mockTableByName("pri_sales19").id)).toBe(false);
  });

  it("clears and selects the entire recommended view", async () => {
    const seen = recordRequests();
    const { user } = start();
    await loaded();

    await user.click(screen.getByRole("checkbox", { name: "Select all tables in this view" }));

    expect(screen.getByText("0 of 146 selected")).toBeInTheDocument();
    expect(tick("pri_sales19")).not.toBeChecked();
    await waitFor(() => {
      expect(saves(seen)).toHaveLength(1);
    });
    const body = (await saves(seen)[0]?.body) as Schemas["SelectionUpdate"];
    expect(body.tables).toHaveLength(74);
    expect(body.tables.every((t) => !t.selected)).toBe(true);

    await user.click(screen.getByRole("checkbox", { name: "Select all tables in this view" }));
    expect(screen.getByText("74 of 146 selected")).toBeInTheDocument();
    expect(tick("pri_sales19")).toBeChecked();
    expect(await screen.findByText("All changes saved")).toBeInTheDocument();
  });

  it("needs at least one table to continue, and says why", async () => {
    const { user } = start();
    await loaded();

    await user.click(screen.getByRole("checkbox", { name: "Select all tables in this view" }));

    expect(screen.getByText("0 of 146 selected")).toBeInTheDocument();
    const next = screen.getByRole("button", { name: /Use these tables/ });
    expect(next).toBeDisabled();
    expect(next).toHaveAccessibleDescription("Select at least 1 table to continue.");
    await waitFor(() => {
      expect(mockState.tableTicks.size).toBe(74);
    });
  });

  it("gently warns when a backup or duplicate is selected", async () => {
    const { user } = start();
    await loaded();
    await chooseView(user, "All");
    await screen.findByRole("checkbox", { name: "Use sales_orders_bkp" });

    expect(screen.queryByText(/This looks like a copy of/)).not.toBeInTheDocument();
    await user.click(tick("sales_orders_bkp"));

    expect(
      within(rowOf("sales_orders_bkp")).getByText(
        "This looks like a copy of sales_orders. Using both can double count.",
      ),
    ).toBeInTheDocument();
    expect(tick("sales_orders_bkp")).toBeChecked();
    expect(await screen.findByText("All changes saved")).toBeInTheDocument();
  });

  it("lets the user tick an unrecommended table without a warning", async () => {
    const { user } = start();
    await loaded();
    await chooseView(user, "All");
    await screen.findByRole("checkbox", { name: "Use exec_view_prefs" });

    await user.click(tick("exec_view_prefs"));

    expect(tick("exec_view_prefs")).toBeChecked();
    expect(screen.getByText("75 of 146 selected")).toBeInTheDocument();
    expect(screen.queryByText(/double count/)).not.toBeInTheDocument();
    expect(await screen.findByText("All changes saved")).toBeInTheDocument();
  });

  it("expands a table to show its columns, pre-selected, with reasons", async () => {
    const seen = recordRequests();
    const { user } = start();
    await loaded();

    const expand = screen.getByRole("button", { name: "Show columns of secondary_kd_data19" });
    expect(expand).toHaveAttribute("aria-expanded", "false");
    await user.click(expand);
    expect(expand).toHaveAttribute("aria-expanded", "true");

    const panel = await screen.findByRole("region", { name: "Columns of secondary_kd_data19" });
    expect(panel.closest("table")).toBeNull();
    const scanCode = await within(panel).findByRole("checkbox", { name: "Use column ScanCode" });
    expect(scanCode).toBeChecked();
    expect(within(panel).getByRole("checkbox", { name: "Use column MobileNumber" })).not.toBeChecked();
    expect(within(panel).getByText("Personal data — we'll hide it anyway")).toBeInTheDocument();
    expect(within(panel).getByText("Personal data — we'll mask it")).toBeInTheDocument();
    expect(within(panel).getByRole("checkbox", { name: "Use column createdIP" })).not.toBeChecked();
    expect(within(panel).getAllByText("date/time").length).toBeGreaterThan(0);

    await user.click(scanCode);
    expect(scanCode).not.toBeChecked();
    await waitFor(() => {
      expect(saves(seen)).toHaveLength(1);
    });
    const body = (await saves(seen)[0]?.body) as Schemas["SelectionUpdate"];
    expect(body.tables).toEqual([]);
    expect(body.columns).toEqual([{ column_id: expect.any(String) as string, selected: false }]);
    expect(await screen.findByText("All changes saved")).toBeInTheDocument();
  });

  it("does not let columns be ticked while their table is not used", async () => {
    const { user } = start();
    await loaded();

    await user.click(tick("secondary_kd_data19"));
    await user.click(screen.getByRole("button", { name: "Show columns of secondary_kd_data19" }));

    const panel = await screen.findByRole("region", { name: "Columns of secondary_kd_data19" });
    expect(await within(panel).findByRole("checkbox", { name: "Use column ScanCode" })).toBeDisabled();
    expect(within(panel).getByText("Tick the table to use its columns.")).toBeInTheDocument();
    expect(await screen.findByText("All changes saved")).toBeInTheDocument();
  });

  it("scrolls a table with 120+ columns without drawing them all, and can filter them", async () => {
    const { user } = start();
    await loaded();

    await user.click(screen.getByRole("button", { name: `Show columns of ${WIDE_TABLE}` }));
    const panel = await screen.findByRole("region", { name: `Columns of ${WIDE_TABLE}` });
    await within(panel).findByRole("checkbox", { name: "Use column snapshot_id" });

    expect(within(panel).getByText(`${String(WIDE_TABLE_COLUMNS)} columns`)).toBeInTheDocument();
    expect(within(panel).getAllByRole("checkbox").length).toBeLessThan(60);

    await user.type(within(panel).getByLabelText("Filter columns"), "west_payout_amount_ytd");
    expect(await within(panel).findByRole("checkbox", { name: "Use column west_payout_amount_ytd" })).toBeInTheDocument();
    expect(within(panel).queryByRole("checkbox", { name: "Use column snapshot_id" })).not.toBeInTheDocument();
  });

  it("sorts tables across the whole view", async () => {
    const { user } = start();
    await loaded();

    const rowsHeader = screen.getByRole("columnheader", { name: /Rows/ });
    await user.click(within(rowsHeader).getByRole("button"));

    expect(rowsHeader).toHaveAttribute("aria-sort", "ascending");
    const counts = () => Array.from(
      screen.getByRole("table", { name: "Tables" }).querySelectorAll("tbody td:nth-child(3)"),
      (cell) => Number(cell.textContent.replace(/\D/g, "")),
    );
    const ascending = counts();
    expect(ascending).toHaveLength(74);
    expect(ascending).toEqual([...ascending].sort((a, b) => a - b));

    await user.click(within(rowsHeader).getByRole("button"));
    expect(rowsHeader).toHaveAttribute("aria-sort", "descending");
    expect(counts()).toEqual([...ascending].reverse());
  });

  it("retries a failed save quietly", async () => {
    const seen = recordRequests();
    const { user } = start();
    mockState.failNextSaves = 2;
    await loaded();

    await user.click(tick("pri_sales19"));

    expect(await screen.findByText("All changes saved", {}, { timeout: 4000 })).toBeInTheDocument();
    expect(saves(seen)).toHaveLength(3);
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(mockState.tableTicks.get(mockTableByName("pri_sales19").id)).toBe(false);
  });

  it("warns after 3 failed saves and keeps the ticks, with Retry", async () => {
    const seen = recordRequests();
    const { user } = start();
    mockState.failNextSaves = 3;
    await loaded();

    await user.click(tick("pri_sales19"));

    const banner = await screen.findByRole("alert", {}, { timeout: 4000 });
    expect(banner).toHaveTextContent("We couldn't save your last changes.");
    expect(saves(seen)).toHaveLength(3);
    expect(tick("pri_sales19")).not.toBeChecked();
    expect(screen.getByText("Not saved")).toBeInTheDocument();

    await user.click(within(banner).getByRole("button", { name: "Retry" }));

    expect(await screen.findByText("All changes saved")).toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(mockState.tableTicks.get(mockTableByName("pri_sales19").id)).toBe(false);
  });

  it("saves, submits Review 1 and opens the Working screen", async () => {
    const seen = recordRequests();
    const { user } = start();
    await loaded();

    await user.click(tick("pri_sales19"));
    await user.click(screen.getByRole("button", { name: /Use these tables/ }));

    expect(await screen.findByRole("heading", { level: 1, name: "We're analysing your data" })).toBeInTheDocument();
    expect(mockState.stage).toBe("understanding");
    const order = seen
      .filter((r) => r.method !== "GET")
      .map((r) => `${r.method} ${r.url.pathname.replace(/^.*\/api/, "")}`);
    expect(order).toEqual(["PATCH /catalog/selection", "POST /onboarding/reviews/1/submit"]);
    expect(mockState.tableTicks.get(mockTableByName("pri_sales19").id)).toBe(false);
  });

  it("explains when the review cannot be submitted", async () => {
    const { user } = start();
    await loaded();
    mockState.stage = "connection";

    await user.click(screen.getByRole("button", { name: /Use these tables/ }));

    expect(await screen.findByRole("alert")).toHaveTextContent("We couldn't submit your choice.");
    expect(screen.getByRole("heading", { level: 1, name: "Choose your data" })).toBeInTheDocument();
  });

  it("goes back to the connection screen", async () => {
    const { user } = start();
    await loaded();

    await user.click(screen.getByRole("button", { name: "Back" }));

    expect(await screen.findByRole("heading", { level: 1, name: "Connect your database" })).toBeInTheDocument();
  });

  it("shows an error with Retry when the tables cannot load", async () => {
    server.use(
      http.get("*/api/catalog/tables", () =>
        HttpResponse.json({ error: { code: "unavailable", message: "Down", details: null, request_id: "x" } }, { status: 503 }),
      ),
    );
    const { user } = start();

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("We couldn't load your tables.");
    server.resetHandlers();
    await user.click(within(alert).getByRole("button", { name: "Retry" }));
    expect(await screen.findByRole("checkbox", { name: "Use pri_sales19" })).toBeInTheDocument();
  });

  it("scrolls smoothly through more than 1,000 tables by drawing only what is visible", async () => {
    const base = toCatalogTable(mockTableByName("pri_sales19"), "sales", true);
    const many: Schemas["CatalogTable"][] = Array.from({ length: 1200 }, (_, i) => ({
      ...base,
      id: `9b000000-0000-4000-8000-${String(i + 1).padStart(12, "0")}`,
      table_name: `fact_sales_part_${String(i + 1).padStart(4, "0")}`,
      group: "sales",
      selected: true,
    }));
    server.use(
      http.get("*/api/catalog/tables", ({ request }) => {
        const url = new URL(request.url);
        const offset = Number(url.searchParams.get("offset") ?? "0");
        const limit = Number(url.searchParams.get("limit") ?? "50");
        return HttpResponse.json({
          total: many.length,
          offset,
          limit,
          items: many.slice(offset, offset + limit),
          groups: [{ key: "sales", label: "Sales", tables: 1200, selected: 1200, collapsed: false }],
          selected_count: 1200,
          tables_found: 1200,
        } satisfies Schemas["CatalogTablePage"]);
      }),
    );
    start();
    expect(await screen.findByRole("checkbox", { name: "Use fact_sales_part_0001" })).toBeInTheDocument();
    const n = new Intl.NumberFormat().format(1200);
    expect(screen.getByText(`${n} of ${n} selected`)).toBeInTheDocument();
    expect(screen.getAllByRole("checkbox", { name: /^Use fact_sales_part_/ }).length).toBeLessThan(100);
  });

  it("is read-only once Review 1 has been submitted", async () => {
    start("understanding");
    await loaded();

    expect(screen.queryByText("You've already chosen your data.")).not.toBeInTheDocument();
    expect(tick("pri_sales19")).toBeDisabled();
    expect(screen.getByRole("checkbox", { name: "Select all tables in this view" })).toBeDisabled();
  });
});
