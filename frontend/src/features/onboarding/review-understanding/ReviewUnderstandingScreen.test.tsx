import { choose, openChoices } from "../../../test/choose";
import { screen, waitFor, within } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";
import type { Schemas } from "../../../api/client";
import { errorBody } from "../../../mocks/data";
import { mockState, resetMockState } from "../../../mocks/handlers";
import { CARD_IDS, type CardsVariant } from "../../../mocks/reviewCards";
import { server } from "../../../mocks/server";
import { renderApp } from "../../../test/render";

const PATH = "/onboarding/check-understanding";
type User = ReturnType<typeof renderApp>["user"];

function start(
  options: { cards?: CardsVariant; role?: Schemas["UserRole"]; stage?: Schemas["OnboardingStage"] } = {},
) {
  resetMockState({
    stage: options.stage ?? "review_2",
    role: options.role ?? "admin",
    cardsVariant: options.cards ?? "default",
  });
  return renderApp(PATH);
}

/** Card actions and bulk calls the screen sends, in order. */
function recordWrites() {
  const seen: { method: string; path: string; body: Promise<unknown> }[] = [];
  server.events.on("request:start", ({ request }) => {
    if (request.method === "GET") return;
    const copy = request.clone();
    seen.push({
      method: request.method,
      path: new URL(request.url).pathname.replace(/^\/api/, ""),
      body: copy.text().then((text) => (text === "" ? null : (JSON.parse(text) as unknown))),
    });
  });
  return seen;
}

async function bodies(seen: ReturnType<typeof recordWrites>, path: string) {
  return Promise.all(seen.filter((r) => r.path === path).map((r) => r.body));
}

const card = (id: string) => mockState.review.cards.find((c) => c.id === id);

async function guided() {
  return screen.findByRole("region", { name: "Guided review" });
}

async function currentTitle(name: string | RegExp) {
  const region = await guided();
  return within(region).findByRole("heading", { level: 2, name });
}

async function reviewTabs() {
  return screen.findByRole("tablist", { name: "Review sections" });
}

async function openTab(user: User, name: RegExp) {
  const tabs = await reviewTabs();
  await user.click(within(tabs).getByRole("tab", { name }));
  return screen.findByRole("tabpanel");
}

function cardNamed(name: string) {
  return screen.getByRole("article", { name });
}

describe("Screen 4 · Check our understanding", () => {
  it("shows the title, the summary bar and opens in guided review", async () => {
    start();

    expect(await screen.findByRole("heading", { level: 1, name: "Check our understanding" })).toBeInTheDocument();
    expect(screen.getByText("Make sure we understood your business and data correctly.")).toBeInTheDocument();
    expect(await screen.findByText("11 need you · 214 auto-approved")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Start review" })).toBeInTheDocument();

    const region = await guided();
    expect(within(region).getByText("Item 1 of 11")).toBeInTheDocument();
    expect(within(region).getByRole("progressbar")).toHaveAttribute("aria-valuemax", "11");
    // Most important first: the misnamed table, with its evidence shown inline.
    await currentTitle("Tertiary Scans");
    expect(within(region).getByText("Every row has an electrician code (KD) and a coil code.")).toBeInTheDocument();
    expect(within(region).getByText("Coil scans rose 6% in November.")).toBeInTheDocument();
    expect(within(region).getByText("High confidence")).toBeInTheDocument();
    expect(within(region).getByText("Found in your data")).toBeInTheDocument();
    for (const name of ["Previous", "Skip for now", "Confirm and next"]) {
      expect(within(region).getByRole("button", { name })).toBeInTheDocument();
    }
    expect(within(region).getByRole("button", { name: "Previous" })).toBeDisabled();
  });

  it("confirms and moves on, saves the action and updates the counts", async () => {
    const seen = recordWrites();
    const { user } = start();
    await currentTitle("Tertiary Scans");

    await user.click(screen.getByRole("button", { name: "Confirm and next" }));

    await currentTitle("Dealer Scheme Payouts");
    // Its 2 open columns are confirmed with the table.
    expect(screen.getByText("Item 2 of 9")).toBeInTheDocument();
    expect(await screen.findByText("8 need you · 214 auto-approved")).toBeInTheDocument();
    await waitFor(() => {
      expect(card(CARD_IDS.tertiaryScans)?.status).toBe("confirmed");
    });
    expect(await bodies(seen, `/cards/${CARD_IDS.tertiaryScans}`)).toEqual([{ action: "confirm" }]);
    expect(await screen.findByText("All changes saved")).toBeInTheDocument();
  });

  it("sends skipped items to the end of the queue", async () => {
    const seen = recordWrites();
    const { user } = start();
    await currentTitle("Tertiary Scans");

    await user.click(screen.getByRole("button", { name: "Skip for now" }));

    await currentTitle("Dealer Scheme Payouts");
    expect(screen.getByText("Item 1 of 11")).toBeInTheDocument();
    expect(await bodies(seen, `/cards/${CARD_IDS.tertiaryScans}`)).toEqual([{ action: "skip" }]);
    // Walk to the end: the skipped table comes back last.
    for (let i = 0; i < 10; i += 1) await user.keyboard("{ArrowDown}");
    await currentTitle("Tertiary Scans");
    expect(screen.getByText("Item 11 of 11")).toBeInTheDocument();
  });

  it("works with the keyboard: C, arrows, U, E and N", async () => {
    const seen = recordWrites();
    const { user } = start();
    await currentTitle("Tertiary Scans");

    await user.keyboard("c");
    await currentTitle("Dealer Scheme Payouts");

    await user.keyboard("{ArrowUp}");
    await currentTitle("Tertiary Scans");
    const region = await guided();
    expect(within(region).getByText("Confirmed")).toBeInTheDocument();

    await user.keyboard("u");
    expect(await within(region).findByRole("button", { name: "Confirm and next" })).toBeInTheDocument();
    await waitFor(() => {
      expect(card(CARD_IDS.tertiaryScans)?.status).toBe("needs_you");
    });
    expect(await bodies(seen, `/cards/${CARD_IDS.tertiaryScans}`)).toEqual([{ action: "confirm" }, { action: "undo" }]);

    await user.keyboard("{ArrowDown}");
    await currentTitle("Dealer Scheme Payouts");
    await user.keyboard("e");
    expect(await screen.findByRole("textbox", { name: "Business name" })).toHaveValue("Dealer Scheme Payouts");
    await user.click(screen.getByRole("button", { name: "Cancel" }));

    await user.keyboard("n");
    const reasons = await screen.findByRole("group", { name: "Why is this not right?" });
    for (const name of ["Wrong name", "Wrong meaning", "Wrong table", "Not used by us", "Other"]) {
      expect(within(reasons).getByRole("button", { name })).toBeInTheDocument();
    }
    expect(screen.getByRole("button", { name: "Keyboard shortcuts" })).toBeInTheDocument();
  });

  it("edits inline: a changed name is saved and counts as changed", async () => {
    const seen = recordWrites();
    const { user } = start();
    await currentTitle("Tertiary Scans");
    await user.keyboard("{ArrowDown}");
    await currentTitle("Dealer Scheme Payouts");

    await user.click(screen.getByRole("button", { name: "Edit" }));
    const name = screen.getByRole("textbox", { name: "Business name" });
    await user.clear(name);
    await user.type(name, "Scheme Payouts");
    await user.click(screen.getByRole("button", { name: "Save and confirm" }));

    await currentTitle("Coil Scan");
    expect(await bodies(seen, `/cards/${CARD_IDS.schemePayouts}`)).toEqual([
      { action: "edit", title: "Scheme Payouts", proposal: card(CARD_IDS.schemePayouts)?.proposal },
    ]);
  });

  it("edits a column's type with the plain words", async () => {
    const seen = recordWrites();
    const { user } = start();
    await currentTitle("Tertiary Scans");
    await user.keyboard("{ArrowDown}{ArrowDown}");
    await currentTitle("Coil Scan");

    await user.click(screen.getByRole("button", { name: "Edit" }));
    const type = screen.getByRole("combobox", { name: "Type" });
    expect(type).toHaveAttribute("data-value", "measure");
    expect(within(await openChoices(user, type)).getAllByRole("option").map((o) => o.textContent)).toEqual(["ID", "Date", "Category", "Amount", "Text"]);
    await choose(user, type, "Category");
    await user.click(screen.getByRole("button", { name: "Save and confirm" }));

    await waitFor(async () => {
      expect(await bodies(seen, `/cards/${CARD_IDS.coilScan}`)).toEqual([
        { action: "edit", title: "Coil Scan", proposal: "Number of coils in the scan.", field_role: "dimension" },
      ]);
    });
  });

  it("marks an item not right with a quick reason, then undoes it", async () => {
    const seen = recordWrites();
    const { user } = start();
    await currentTitle("Tertiary Scans");

    await user.click(screen.getByRole("button", { name: "Not right" }));
    await user.click(screen.getByRole("button", { name: "Wrong table" }));

    await currentTitle("Dealer Scheme Payouts");
    expect(await bodies(seen, `/cards/${CARD_IDS.tertiaryScans}`)).toEqual([{ action: "reject", reason: "wrong_table" }]);

    await user.click(screen.getByRole("button", { name: "Previous" }));
    const region = await guided();
    expect(within(region).getByText("Marked not right")).toBeInTheDocument();
    await user.click(within(region).getByRole("button", { name: "Undo" }));
    expect(await within(region).findByRole("button", { name: "Confirm and next" })).toBeInTheDocument();
  });

  it("'Wrong name' opens the editor; 'Other' asks what is wrong", async () => {
    const seen = recordWrites();
    const { user } = start();
    await currentTitle("Tertiary Scans");

    await user.click(screen.getByRole("button", { name: "Not right" }));
    await user.click(screen.getByRole("button", { name: "Wrong name" }));
    expect(screen.getByRole("textbox", { name: "Business name" })).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Just mark not right" }));
    await currentTitle("Dealer Scheme Payouts");

    await user.click(screen.getByRole("button", { name: "Not right" }));
    await user.click(screen.getByRole("button", { name: "Other" }));
    await user.type(screen.getByRole("textbox", { name: "What's wrong?" }), "We stopped this scheme in 2024.");
    await user.click(screen.getByRole("button", { name: "Mark not right" }));
    await currentTitle("Coil Scan");

    expect(await bodies(seen, `/cards/${CARD_IDS.tertiaryScans}`)).toEqual([{ action: "reject", reason: "wrong_name" }]);
    expect(await bodies(seen, `/cards/${CARD_IDS.schemePayouts}`)).toEqual([
      { action: "reject", reason: "other", note: "We stopped this scheme in 2024." },
    ]);
  });

  it("business facts: only the wording can change", async () => {
    const seen = recordWrites();
    const { user } = start();
    await currentTitle("Tertiary Scans");
    for (let i = 0; i < 4; i += 1) await user.keyboard("{ArrowDown}");
    await currentTitle(/^FMEG \(fans, lights and appliances\)/);

    await user.click(screen.getByRole("button", { name: "Edit" }));
    expect(screen.queryByRole("textbox", { name: "Description" })).not.toBeInTheDocument();
    const fact = screen.getByRole("textbox", { name: "What we understood" });
    await user.clear(fact);
    await user.type(fact, "FMEG is a separate business line");
    await user.click(screen.getByRole("button", { name: "Save and confirm" }));

    await currentTitle(/^Sells through distributors/);
    expect(await bodies(seen, `/cards/${CARD_IDS.fmegLine}`)).toEqual([
      { action: "edit", title: "FMEG is a separate business line" },
    ]);
    await waitFor(() => {
      expect(card(CARD_IDS.fmegLine)?.edited).toBe(true);
    });
  });

  it("shows where a fact came from: data and website", async () => {
    const { user } = start();
    const panel = await openTab(user, /Your business/);
    const fact = within(panel).getByRole("article", { name: /^FMEG/ });
    expect(within(fact).getByText("Found in your data + website")).toBeInTheDocument();
  });

  it("finishes with 'That's everything that needed you.' and opens the tabs", async () => {
    const { user } = start({ cards: "in-progress" });
    const region = await guided();
    // 7 still need you, and the one skipped earlier comes last.
    expect(await within(region).findByText("Item 1 of 8")).toBeInTheDocument();

    for (let i = 0; i < 8; i += 1) {
      await within(region).findByText(`Item ${String(i + 1)} of 8`);
      await user.click(within(region).getByRole("button", { name: /^(Confirm and next|Save and next)$/ }));
    }

    expect(await within(region).findByText("That's everything that needed you.")).toBeInTheDocument();
    await user.click(within(region).getByRole("button", { name: "Review the rest" }));
    expect(await screen.findByRole("tablist", { name: "Review sections" })).toBeInTheDocument();
  });

  it("shows guided review and six sections together with live counters", async () => {
    const { user } = start();
    const tabs = await reviewTabs();

    const names = within(tabs)
      .getAllByRole("tab")
      .map((t) => t.textContent);
    expect(names).toEqual([
      "Guided review11 to review",
      "Your business2 to review",
      "Tables & columns4 to review",
      "Personal data3 to review",
      "Data problems1 to review",
      "Terms1 to review",
      "Auto-approved214",
    ]);

    await user.click(within(tabs).getByRole("tab", { name: /Data problems/ }));
    await user.click(within(cardNamed("Retailer type is written in different ways")).getByRole("button", { name: "Save" }));
    await waitFor(() => {
      expect(within(tabs).getByRole("tab", { name: /Data problems/ })).toHaveTextContent(/^Data problems$/);
    });
  });

  it("returns to the same guided item when switching tabs with the keyboard", async () => {
    const { user } = start();
    await currentTitle("Tertiary Scans");
    await user.keyboard("{ArrowDown}");
    const tabs = await reviewTabs();
    const guidedTab = within(tabs).getByRole("tab", { name: /Guided review/ });
    guidedTab.focus();
    await user.keyboard("{ArrowRight}");
    expect(within(tabs).getByRole("tab", { name: /Your business/ })).toHaveFocus();
    await user.keyboard("{ArrowLeft}");
    expect(guidedTab).toHaveFocus();
    expect(guidedTab).toHaveAttribute("aria-selected", "true");
    await currentTitle("Dealer Scheme Payouts");
  });

  it("lists misnamed tables first with their note, and shows columns when a table opens", async () => {
    const { user } = start();
    const panel = await openTab(user, /Tables & columns/);

    const titles = within(panel)
      .getAllByRole("article")
      .filter((a) => a.dataset.kind === "table")
      .map((a) => a.getAttribute("aria-label"));
    expect(titles[0]).toBe("Tertiary Scans");
    expect(
      within(panel).getByText("The name says secondary, but the data is electrician scans, so we've called it Tertiary Scans."),
    ).toBeInTheDocument();
    expect(within(panel).getByText("dbo.sec_kd_scan_tbl")).toBeInTheDocument();

    await user.click(within(cardNamed("Tertiary Scans")).getByRole("button", { name: /Columns/ }));
    const columns = within(panel).getByRole("list", { name: "Columns of Tertiary Scans" });
    expect(within(columns).getByText("Scan Code")).toBeInTheDocument();
    expect(within(columns).getByText("Coil Scan")).toBeInTheDocument();
    expect(within(columns).getAllByText("Amount").length).toBeGreaterThan(0);
  });

  it("keeps a table's columns after the table is confirmed", async () => {
    const { user } = start();
    const panel = await openTab(user, /Tables & columns/);
    await user.click(within(cardNamed("Tertiary Scans")).getByRole("button", { name: "Confirm" }));
    await waitFor(() => {
      expect(within(cardNamed("Tertiary Scans")).getByRole("button", { name: "Undo" })).toBeInTheDocument();
    });

    await user.click(within(cardNamed("Tertiary Scans")).getByRole("button", { name: /Columns/ }));
    expect(within(panel).getByRole("list", { name: "Columns of Tertiary Scans" })).toHaveTextContent("Coil Scan");
  });

  it("guided review skips items already answered in the tabs", async () => {
    const { user } = start();
    await currentTitle("Tertiary Scans");
    await openTab(user, /Tables & columns/);
    await user.click(within(cardNamed("Tertiary Scans")).getByRole("button", { name: "Confirm" }));
    await waitFor(() => {
      expect(within(cardNamed("Tertiary Scans")).getByRole("button", { name: "Undo" })).toBeInTheDocument();
    });

    await user.click(within(await reviewTabs()).getByRole("tab", { name: /Guided/ }));
    const region = await guided();
    expect(await within(region).findByText("Item 1 of 8")).toBeInTheDocument();
    await currentTitle("Dealer Scheme Payouts");
  });

  it("confirming a table confirms its open columns too", async () => {
    const seen = recordWrites();
    const { user } = start();
    await currentTitle("Tertiary Scans");
    await user.click(screen.getByRole("button", { name: "Confirm and next" }));
    await waitFor(async () => {
      const bulk = (await bodies(seen, "/cards/bulk")) as { action: string; card_ids: string[] }[];
      expect(bulk).toHaveLength(1);
      expect(bulk[0]?.action).toBe("confirm_selected");
      expect(bulk[0]?.card_ids).toHaveLength(2);
    });
  });

  it("shows a plain message, not a search, when there are no tables", async () => {
    resetMockState({ stage: "review_2", role: "admin", cardsVariant: "default" });
    mockState.review.cards = mockState.review.cards.filter(
      (c) => !["dataset", "field", "value_mapping", "table", "column"].includes(c.object_type ?? ""),
    );
    const { user } = renderApp(PATH);
    const panel = await openTab(user, /Tables & columns/);
    expect(within(panel).getByText("No tables to check.")).toBeInTheDocument();
    expect(within(panel).queryByRole("button", { name: "Clear search" })).not.toBeInTheDocument();
  });

  it("hides technical names from business reviewers", async () => {
    const { user } = start({ role: "business_reviewer" });
    await currentTitle("Tertiary Scans");

    expect(screen.queryByText("dbo.sec_kd_scan_tbl")).not.toBeInTheDocument();
    const panel = await openTab(user, /Tables & columns/);
    expect(within(panel).queryByText(/dbo\./)).not.toBeInTheDocument();
    // Columns still sit under their table without technical names.
    await user.click(within(cardNamed("Tertiary Scans")).getByRole("button", { name: /Columns/ }));
    expect(within(panel).getByRole("list", { name: "Columns of Tertiary Scans" })).toHaveTextContent("Coil Scan");
    expect(within(panel).queryByRole("region", { name: "Other columns" })).not.toBeInTheDocument();
  });

  it("business reviewers review meanings; personal data and data problems wait for a data owner", async () => {
    const { user } = start({ role: "business_reviewer" });
    const region = await guided();
    expect(await within(region).findByText("Item 1 of 7")).toBeInTheDocument();

    const panel = await openTab(user, /Personal data/);
    expect(within(panel).getByText("Only a data owner or admin can change personal data.")).toBeInTheDocument();
    expect(within(panel).getByRole("combobox", { name: "What we'll do with Mobile Number (3 tables)" })).toBeDisabled();
  });

  it("data owners review personal data and data problems, but cannot submit", async () => {
    const { user } = start({ role: "data_owner" });
    const region = await guided();
    expect(await within(region).findByText("Item 1 of 4")).toBeInTheDocument();

    const submit = screen.getByRole("button", { name: "Confirm and continue" });
    expect(submit).toBeDisabled();
    expect(screen.getByRole("tooltip", { hidden: true })).toHaveTextContent(
      "Only a business reviewer or admin can submit this review.",
    );

    const panel = await openTab(user, /Tables & columns/);
    expect(within(panel).getByText("dbo.sec_kd_scan_tbl")).toBeInTheDocument();
    // Meanings are for business reviewers: shown, but not changeable here.
    expect(within(cardNamed("Tertiary Scans")).queryByRole("button", { name: "Confirm" })).not.toBeInTheDocument();
  });

  it("hides personal data by default; Show needs confirmation", async () => {
    const seen = recordWrites();
    const { user } = start({ role: "data_owner" });
    const panel = await openTab(user, /Personal data/);

    expect(within(panel).getByRole("button", { name: /Hide all personal data/ })).toHaveAttribute("aria-pressed", "true");
    const choice = within(panel).getByRole("combobox", { name: "What we'll do with Mobile Number (3 tables)" });
    expect(choice).toHaveAttribute("data-value", "hide");
    expect(within(await openChoices(user, choice)).getAllByRole("option").map((o) => o.textContent)).toEqual(["Hide", "Mask", "Count only", "Show"]);
    expect(within(panel).getAllByText("Never used or shown").length).toBeGreaterThan(0);

    await choose(user, choice, "Show");
    const dialog = await screen.findByRole("alertdialog");
    expect(dialog).toHaveTextContent("Anyone with access will see this data. Are you sure?");
    await user.click(within(dialog).getByRole("button", { name: "Cancel" }));
    expect(choice).toHaveAttribute("data-value", "hide");
    expect(await bodies(seen, `/cards/${CARD_IDS.mobileNumber}`)).toEqual([]);

    await choose(user, choice, "Show");
    await user.click(within(await screen.findByRole("alertdialog")).getByRole("button", { name: "Show in full" }));
    await waitFor(async () => {
      expect(await bodies(seen, `/cards/${CARD_IDS.mobileNumber}`)).toEqual([{ action: "edit", pii_action: "allow" }]);
    });
    expect(within(panel).getByRole("button", { name: /Hide all personal data/ })).toHaveAttribute("aria-pressed", "false");

    await user.click(within(panel).getByRole("button", { name: /Hide all personal data/ }));
    await waitFor(async () => {
      expect((await bodies(seen, `/cards/${CARD_IDS.mobileNumber}`)).at(-1)).toEqual({ action: "edit", pii_action: "hide" });
    });
  });

  it("data problems reassure, show what they affect, and offer Save / Save all / Leave it", async () => {
    const seen = recordWrites();
    const { user } = start();
    const panel = await openTab(user, /Data problems/);

    expect(
      within(panel).getByText(
        "Saving keeps a note of the problem for answering questions and applies the fix shown in our model. Your database is never changed.",
      ),
    ).toBeInTheDocument();
    expect(within(panel).getByRole("button", { name: "Save all" })).toBeInTheDocument();
    const problem = cardNamed("Retailer type is written in different ways");
    expect(within(problem).getByText("Affects 6 metrics")).toBeInTheDocument();
    expect(within(problem).getByText("Fix: Treat them as the same.")).toBeInTheDocument();

    await user.click(within(problem).getByRole("button", { name: "Leave it" }));
    expect(await within(problem).findByText("Left as it is")).toBeInTheDocument();
    expect(await bodies(seen, `/cards/${CARD_IDS.retailerType}`)).toEqual([
      { action: "reject", reason: "other", note: "Leave it as it is." },
    ]);
  });

  it("opens the evidence drawer from a card and closes it with Esc", async () => {
    const { user } = start();
    await openTab(user, /Data problems/);

    await user.click(within(cardNamed("Retailer type is written in different ways")).getByRole("button", { name: /Why we think this/ }));
    const drawer = await screen.findByRole("dialog", { name: "Why we think this" });
    expect(within(drawer).getByText("3 spellings of the same type.")).toBeInTheDocument();
    expect(within(drawer).getByText("5,280 rows use “retailer ” or “RETAILER”")).toBeInTheDocument();
    expect(within(drawer).getByText("RETAILER")).toBeInTheDocument();
    expect(within(drawer).getByText("Technical details")).toBeInTheDocument();

    await user.keyboard("{Escape}");
    await waitFor(() => {
      expect(screen.queryByRole("dialog", { name: "Why we think this" })).not.toBeInTheDocument();
    });
  });

  it("terms: unsure meanings are flagged and synonyms are editable tags", async () => {
    const seen = recordWrites();
    const { user } = start();
    const panel = await openTab(user, /Terms/);

    const pso = cardNamed("PSO");
    expect(within(pso).getByText("We weren't sure — please check")).toBeInTheDocument();
    expect(within(pso).getByText("state office")).toBeInTheDocument();
    await user.type(within(pso).getByRole("textbox", { name: "Add a synonym for PSO" }), "state sales office{Enter}");
    await waitFor(async () => {
      expect(await bodies(seen, `/cards/${CARD_IDS.pso}`)).toEqual([
        { action: "edit", synonyms: ["state office", "state sales office"] },
      ]);
    });
    expect(within(panel).getByRole("button", { name: "Add a term" })).toBeInTheDocument();
  });

  it("every tab can be searched; terms also match what people also say", async () => {
    const { user } = start();
    const panel = await openTab(user, /Terms/);

    await user.type(within(panel).getByRole("searchbox", { name: "Search terms and what people also say" }), "state office");
    expect(cardNamed("PSO")).toBeInTheDocument();
    await user.clear(within(panel).getByRole("searchbox", { name: "Search terms and what people also say" }));
    await user.type(within(panel).getByRole("searchbox", { name: "Search terms and what people also say" }), "zzzz");
    expect(within(panel).getByText("Nothing matches “zzzz”.")).toBeInTheDocument();

    const problems = await openTab(user, /Data problems/);
    expect(within(problems).getByRole("searchbox", { name: "Search data problems" })).toBeInTheDocument();
  });

  it("a word typed for a term is kept when the person clicks away without Enter", async () => {
    const seen = recordWrites();
    const { user } = start();
    await openTab(user, /Terms/);

    const pso = cardNamed("PSO");
    await user.type(within(pso).getByRole("textbox", { name: "Add a synonym for PSO" }), "sell-in");
    await user.click(document.body);
    await waitFor(async () => {
      expect(await bodies(seen, `/cards/${CARD_IDS.pso}`)).toEqual([
        { action: "edit", synonyms: ["state office", "sell-in"] },
      ]);
    });
  });

  it("auto-approved items are searchable and each can be changed", async () => {
    const { user } = start();
    const panel = await openTab(user, /Auto-approved/);

    expect(within(panel).getByText("214 items")).toBeInTheDocument();
    await user.type(within(panel).getByRole("searchbox", { name: "Search auto-approved items" }), "Primary Sales");
    const row = await within(panel).findByRole("article", { name: "Primary Sales" });
    await user.click(within(row).getByRole("button", { name: "Change" }));
    expect(within(row).getByRole("button", { name: "Edit" })).toBeInTheDocument();
    expect(within(row).getByRole("button", { name: "Not right" })).toBeInTheDocument();
  });

  it("bulk: confirm selected cards with the bulk bar, then undo", async () => {
    const seen = recordWrites();
    const { user } = start();
    const panel = await openTab(user, /Tables & columns/);

    await user.click(within(panel).getByRole("checkbox", { name: "Select Tertiary Scans" }));
    await user.click(within(panel).getByRole("checkbox", { name: "Select Dealer Scheme Payouts" }));
    const bar = screen.getByRole("region", { name: "Bulk actions" });
    expect(within(bar).getByText("2 selected")).toBeInTheDocument();
    await user.click(within(bar).getByRole("button", { name: "Confirm all" }));

    const toast = await screen.findByText("Confirmed 2 items");
    expect(await screen.findByText("9 need you · 214 auto-approved")).toBeInTheDocument();
    expect(await bodies(seen, "/cards/bulk")).toEqual([
      { action: "confirm_selected", card_ids: [CARD_IDS.tertiaryScans, CARD_IDS.schemePayouts] },
    ]);

    await user.click(within(toast.closest("[data-toast]") as HTMLElement).getByRole("button", { name: "Undo" }));
    expect(await screen.findByText("11 need you · 214 auto-approved")).toBeInTheDocument();
    const sent = (await bodies(seen, "/cards/bulk")) as { action: string; batch_id?: string }[];
    expect(sent[1]?.action).toBe("undo");
  });

  it("'Confirm all high-confidence' confirms a section at once, with Undo", async () => {
    const seen = recordWrites();
    const { user } = start();
    const panel = await openTab(user, /Personal data/);

    await user.click(within(panel).getByRole("button", { name: "Confirm all high-confidence" }));

    expect(await screen.findByText("Confirmed 1 high-confidence item")).toBeInTheDocument();
    expect(await bodies(seen, "/cards/bulk")).toEqual([{ action: "confirm_high_confidence", review: 2, section: "privacy" }]);
    await waitFor(() => {
      expect(card(CARD_IDS.mobileNumber)?.status).toBe("confirmed");
    });
  });

  it("submit is disabled while items need you, and jumps to the first one", async () => {
    const { user } = start();
    await currentTitle("Tertiary Scans");
    await user.keyboard("{ArrowDown}{ArrowDown}");
    await openTab(user, /Your business/);

    expect(screen.getByRole("button", { name: "Confirm and continue" })).toBeDisabled();
    expect(screen.getByText("11 items still need you")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Go to the first one" }));
    await currentTitle("Tertiary Scans");
  });

  it("shows the submit summary, then submits and opens the Working screen", async () => {
    const { user } = start({ cards: "answered" });
    const submit = await screen.findByRole("button", { name: "Confirm and continue" });
    await waitFor(() => {
      expect(submit).toBeEnabled();
    });

    await user.click(submit);
    const dialog = await screen.findByRole("dialog", { name: "Submit your review?" });
    expect(dialog).toHaveTextContent("You confirmed 9, changed 2, marked 1 not right. 214 were auto-approved.");
    expect(dialog).toHaveTextContent("1 item left for later moves to the next review.");
    await user.click(within(dialog).getByRole("button", { name: "Go back" }));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();

    await user.click(submit);
    await user.click(within(await screen.findByRole("dialog")).getByRole("button", { name: "Submit" }));
    expect(await screen.findByRole("heading", { level: 1, name: "We're analysing your data" })).toBeInTheDocument();
    expect(mockState.stage).toBe("modeling");
  });

  it("explains a 409 when items still need you at submit time", async () => {
    const { user } = start({ cards: "answered" });
    server.use(
      http.post("*/api/onboarding/reviews/2/submit", () =>
        HttpResponse.json(errorBody("needs_you", "1 items still need you.", { needs_you: 1 }), { status: 409 }),
      ),
    );
    const submit = await screen.findByRole("button", { name: "Confirm and continue" });
    await waitFor(() => {
      expect(submit).toBeEnabled();
    });
    await user.click(submit);
    await user.click(within(await screen.findByRole("dialog")).getByRole("button", { name: "Submit" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("Some items still need you.");
  });

  it("retries a failed save, warns after 3 failures and offers Retry", async () => {
    const { user } = start();
    mockState.failNextSaves = 3;
    await currentTitle("Tertiary Scans");

    await user.click(screen.getByRole("button", { name: "Confirm and next" }));

    const alert = await screen.findByRole("alert", {}, { timeout: 4000 });
    expect(alert).toHaveTextContent("We couldn't save your last changes.");
    expect(screen.getByText("Not saved")).toBeInTheDocument();
    // The answer stays on the page meanwhile.
    // The table and one of its columns are answered on the page; the rest wait for the retry.
    expect(screen.getByText("9 need you · 214 auto-approved")).toBeInTheDocument();

    await user.click(within(alert).getByRole("button", { name: "Retry" }));
    expect(await screen.findByText("All changes saved")).toBeInTheDocument();
    expect(card(CARD_IDS.tertiaryScans)?.status).toBe("confirmed");
  });

  it("is read-only after submitting, with Request a change", async () => {
    const seen = recordWrites();
    const { user } = start({ stage: "modeling", cards: "answered" });

    expect(await screen.findByRole("button", { name: "Continue" })).toBeEnabled();
    expect(screen.queryByText("You've already checked our understanding.")).not.toBeInTheDocument();
    const panel = await screen.findByRole("tabpanel");
    expect(within(panel).queryByRole("button", { name: /^(Confirm|Looks right|Edit)$/ })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Undo" })).not.toBeInTheDocument();

    const fact = within(panel).getByRole("article", { name: /^Sells through distributors/ });
    await user.click(within(fact).getByRole("button", { name: "Request a change" }));
    await user.type(within(fact).getByRole("textbox", { name: "What should change?" }), "Electricians also buy directly.");
    await user.click(within(fact).getByRole("button", { name: "Send request" }));
    expect(await screen.findByText("Change requested. We'll re-run the steps after it.")).toBeInTheDocument();
    expect(await bodies(seen, "/reviews/2/change-requests")).toEqual([
      { card_id: CARD_IDS.channels, reason: "Electricians also buy directly." },
    ]);
    expect(screen.getByRole("button", { name: "Continue" })).toBeEnabled();
  });

  it("shows empty states when nothing needs you and nothing was found", async () => {
    const { user } = start({ cards: "empty" });
    const region = await guided();
    expect(await within(region).findByText("That's everything that needed you.")).toBeInTheDocument();
    expect(screen.getByText("Nothing needs you · 207 auto-approved")).toBeInTheDocument();

    let panel = await openTab(user, /Data problems/);
    expect(within(panel).getByText("No data problems found.")).toBeInTheDocument();
    await user.click(screen.getByRole("tab", { name: /Personal data/ }));
    panel = await screen.findByRole("tabpanel");
    expect(within(panel).getByText("No personal data found.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Confirm and continue" })).toBeEnabled();
  });
});

describe("Screen 4 · the user adds and edits their own items", () => {
  /** Answer an add like the backend: a confirmed card, kept so the refetch shows it. */
  function acceptAdds() {
    server.use(
      http.post("*/reviews/2/items/:kind", async ({ request, params }) => {
        const body = (await request.json()) as Record<string, string | undefined>;
        const section = { facts: "business", terms: "terms", "data-problems": "issues", "value-meanings": "tables", "personal-data": "privacy" }[
          String(params.kind)
        ] as Schemas["CardSection"];
        const title = body.term ?? body.value ?? body.meaning ?? "Problem in your data";
        const added = {
          ...mockState.review.cards[0],
          id: crypto.randomUUID(),
          section,
          title,
          proposal: typeof body.definition === "string" ? body.definition : null,
          status: "confirmed",
          object_type: "glossary_term",
          object_id: crypto.randomUUID(),
          evidence: { why: ["Added by you"], numbers: [], samples: [], chart: null, source: "user", details: {} },
        } as Schemas["ReviewCard"];
        mockState.review.cards.push(added);
        return HttpResponse.json(added, { status: 201 });
      }),
    );
  }

  it("adds a term with its meaning and synonyms; it shows as confirmed", async () => {
    acceptAdds();
    const seen = recordWrites();
    const { user } = start();
    const panel = await openTab(user, /Terms/);

    await user.click(within(panel).getByRole("button", { name: "Add a term" }));
    const form = within(panel).getByRole("form", { name: "Add a term" });
    expect(within(form).getByRole("button", { name: "Save" })).toBeDisabled();
    await user.type(within(form).getByRole("textbox", { name: "Term" }), "GT");
    await user.type(within(form).getByRole("textbox", { name: "Meaning" }), "General trade");
    await user.type(within(form).getByRole("textbox", { name: "People also say (comma separated)" }), "kirana, local shops");
    await user.click(within(form).getByRole("button", { name: "Save" }));

    expect(await bodies(seen, "/reviews/2/items/terms")).toEqual([
      { term: "GT", definition: "General trade", synonyms: ["kirana", "local shops"] },
    ]);
    expect(await within(panel).findByRole("article", { name: "GT" })).toBeInTheDocument();
    expect(within(panel).queryByRole("form", { name: "Add a term" })).not.toBeInTheDocument();
  });

  it("adds a business fact and a data problem", async () => {
    acceptAdds();
    const seen = recordWrites();
    const { user } = start();
    let panel = await openTab(user, /Your business/);
    await user.click(within(panel).getByRole("button", { name: "Add a fact" }));
    let form = within(panel).getByRole("form", { name: "Add a fact" });
    await choose(user, within(form).getByRole("combobox", { name: "Kind of fact" }), "channel");
    await user.type(within(form).getByRole("textbox", { name: "What is true about your business" }), "Modern trade");
    await user.click(within(form).getByRole("button", { name: "Save" }));
    expect(await bodies(seen, "/reviews/2/items/facts")).toEqual([{ fact_type: "channel", value: "Modern trade" }]);

    panel = await openTab(user, /Data problems/);
    await user.click(within(panel).getByRole("button", { name: "Add a data problem" }));
    form = within(panel).getByRole("form", { name: "Add a data problem" });
    await user.type(within(form).getByRole("textbox", { name: "What is wrong" }), "Old rows are wrong");
    await choose(user, within(form).getByRole("combobox", { name: "How serious" }), "critical");
    await user.click(within(form).getByRole("button", { name: "Save" }));
    expect(await bodies(seen, "/reviews/2/items/data-problems")).toEqual([
      { description: "Old rows are wrong", severity: "critical", field_id: null },
    ]);
  });

  it("shows why an add was refused and keeps the form open", async () => {
    server.use(
      http.post("*/reviews/2/items/terms", () =>
        HttpResponse.json(errorBody("already_exists", "This term is already in the list. Change it there."), { status: 409 }),
      ),
    );
    const { user } = start();
    const panel = await openTab(user, /Terms/);
    await user.click(within(panel).getByRole("button", { name: "Add a term" }));
    const form = within(panel).getByRole("form", { name: "Add a term" });
    await user.type(within(form).getByRole("textbox", { name: "Term" }), "PSO");
    await user.type(within(form).getByRole("textbox", { name: "Meaning" }), "Anything");
    await user.click(within(form).getByRole("button", { name: "Save" }));

    expect(await within(form).findByRole("alert")).toHaveTextContent("This term is already in the list. Change it there.");
  });

  it("offers adds only in the tabs the role may change", async () => {
    const { user } = start({ role: "data_owner" });
    const column = card(CARD_IDS.coilScan);
    if (column !== undefined) column.object_id = "00000000-0000-4000-8000-00000000c011";
    let panel = await openTab(user, /Terms/);
    expect(within(panel).queryByRole("button", { name: "Add a term" })).not.toBeInTheDocument();
    panel = await openTab(user, /Data problems/);
    expect(within(panel).getByRole("button", { name: "Add a data problem" })).toBeInTheDocument();
    panel = await openTab(user, /Personal data/);
    expect(within(panel).getByRole("button", { name: "Mark a column as personal data" })).toBeInTheDocument();
  });

  it("edits a confirmed item straight from its row, keeping Undo", async () => {
    const seen = recordWrites();
    const { user } = start();
    const panel = await openTab(user, /Your business/);
    const fact = within(panel).getByRole("article", { name: /^FMEG/ });
    await user.click(within(fact).getByRole("button", { name: "Looks right" }));

    const row = await within(panel).findByRole("article", { name: /^FMEG/ });
    expect(await within(row).findByRole("button", { name: "Undo" })).toBeInTheDocument();
    await user.click(within(row).getByRole("button", { name: /^Edit FMEG/ }));
    const text = within(panel).getByRole("textbox", { name: "What we understood" });
    await user.clear(text);
    await user.type(text, "FMEG is its own business line");
    await user.click(within(panel).getByRole("button", { name: "Save and confirm" }));

    await waitFor(async () => {
      expect(await bodies(seen, `/cards/${CARD_IDS.fmegLine}`)).toEqual([
        { action: "confirm" },
        { action: "edit", title: "FMEG is its own business line" },
      ]);
    });
  });

  it("edits an auto-approved item straight from its row", async () => {
    const { user } = start();
    const panel = await openTab(user, /Auto-approved/);
    await user.type(within(panel).getByRole("searchbox", { name: "Search auto-approved items" }), "Primary Sales");
    const row = await within(panel).findByRole("article", { name: "Primary Sales" });

    await user.click(within(row).getByRole("button", { name: "Edit Primary Sales" }));

    expect(within(row).getByRole("textbox", { name: "Business name" })).toHaveValue("Primary Sales");
  });
});
