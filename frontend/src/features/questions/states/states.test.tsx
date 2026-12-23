import { screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { resetMockState } from "../../../mocks/handlers";
import { renderApp } from "../../../test/render";
import { cases, type CaseId } from "./cases";
import { salesNov, stores, targets, total } from "./data";

vi.mock("../plots", () => ({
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

/** Text that each screen must show. */
const content: Record<CaseId, string[]> = {
  "question-back": ["Which sales number do you mean?", "Units sold"],
  "cannot-answer": ["I cannot answer this", "Show the last six months instead"],
  "no-data": ["No data found for West", "does not mean that the value is zero"],
  partial: ["Only a part of your question was found", "Not found: store visitors"],
  error: ["Something went wrong", "Try again"],
  "no-access": ["I cannot answer this with your access"],
  "several-answers": ["Summary", "Parts that were not answered", "I cannot forecast future values"],
  "text-left-out": ["The text was left out because a number did not match", "€1,200,000"],
  notes: ["December is not finished", "has no region", "no value for this period"],
  "old-data": ["This data is old", "30 November 2026"],
  feedback: ["Not rated yet.", "Marked as correct", "Marked as wrong"],
  blocks: ["Loading…", "Sales by region could not be loaded", "Orders by region could not be loaded"],
  "no-number": ["What does net sales mean?", "Regions (4)", "You can ask about"],
  "data-problem": ["the total may be too low", "Part of the data behind this answer has a known problem"],
  target: ["Better than target", "Worse than target", "Monthly sales target 2026"],
  "no-target": ["No matching target exists", "15,000 orders"],
  rules: ["Business rules", "Cancelled orders are not counted"],
  masked: ["Names are masked", "A*** K***"],
  "small-groups": ["Fewer than 5", "No total is shown"],
  "level-down": ["One level down", "Net sales by region"],
  notice: ["Notice · 10–12 November 2026", "does not say that the event changed the numbers"],
};

async function open(hash: string) {
  vi.stubGlobal("scrollTo", vi.fn());
  resetMockState({ stage: "published", role: "admin" });
  history.replaceState(null, "", hash);
  const view = renderApp("/questions");
  await screen.findByRole("button", { name: "Explore" });
  return view;
}
const main = () => screen.getByRole("main");

it("has 21 cases with their own addresses", () => {
  expect(cases.map((c) => c.no)).toEqual(Array.from({ length: 21 }, (_, i) => i + 1));
  expect(new Set(cases.map((c) => c.id)).size).toBe(21);
});

it("lists every case in Explore and opens it at its address", async () => {
  const { user } = await open("#ask");
  for (const c of cases) {
    await user.click(screen.getByRole("button", { name: "Explore" }));
    const sheet = within(screen.getByRole("dialog"));
    await user.click(sheet.getByRole("button", { name: c.title }));
    expect(await screen.findByRole("heading", { name: c.title, level: 1 })).toBeVisible();
    expect(location.hash).toBe("#case/" + c.id);
    expect(screen.queryByRole("dialog")).toBeNull();
  }
  // 21 rounds of the sheet need more than the default 5 seconds on a busy machine.
}, 30000);

describe.each(cases)("case $no: $id", ({ id }) => {
  it("opens from its address and shows its content, with no stated cause", async () => {
    await open("#case/" + id);
    for (const text of content[id]) expect(main()).toHaveTextContent(text);
    expect(main().textContent).not.toMatch(/because of|drove|driven by|caused|due to/i);
  });
});

it("keeps the numbers consistent", () => {
  expect(total(salesNov)).toBe(1200000);
  expect(total(targets)).toBe(1150000);
  for (const r of salesNov)
    expect(total(stores.filter((s) => s.region === r.name).map((s) => ({ name: s.store, value: s.value })))).toBe(
      r.value,
    );
});

it("goes down to stores and back", async () => {
  const { user } = await open("#case/level-down");
  const down = () => screen.getByRole("button", { name: "One level down" });
  await user.click(screen.getByRole("button", { name: "North" }));
  expect(main()).toHaveTextContent("Net sales by city");
  expect(main()).toHaveTextContent("Net sales were €412,000.");
  await user.click(down());
  expect(main()).toHaveTextContent("There is no lower level.");
  expect(down()).toBeDisabled();
  await user.click(screen.getByRole("button", { name: "One level up" }));
  await user.click(screen.getByRole("button", { name: "One level up" }));
  expect(main()).toHaveTextContent("Net sales were €1,200,000.");
});

it("does not give the hidden small group a number or a total", async () => {
  await open("#case/small-groups");
  const table = screen.getByRole("table");
  expect(within(table).getByRole("row", { name: "East Fewer than 5" })).toBeVisible();
  expect(within(table).queryByText("Total")).toBeNull();
  expect(screen.getAllByRole("listitem").map((li) => li.textContent)).toEqual(["North42", "South31", "West18"]);
});

it("keeps two people with the same masked name as two numbered rows", async () => {
  await open("#case/masked");
  const rows = within(screen.getByRole("table")).getAllByRole("row", { name: /A\*\*\* K\*\*\*/ });
  expect(rows.map((r) => r.firstChild?.textContent)).toEqual(["1", "2"]);
});

it("rates an answer, and takes a note for a wrong one", async () => {
  const { user } = await open("#case/feedback");
  const first = within(screen.getAllByRole("group", { name: "Rate this answer" })[0] ?? main());
  const wrong = first.getByRole("button", { name: "Wrong" });
  expect(wrong).toHaveAttribute("aria-pressed", "false");
  await user.click(wrong);
  expect(wrong).toHaveAttribute("aria-pressed", "true");
  await user.type(screen.getAllByLabelText("What is wrong? (optional)")[0] ?? main(), "Too low");
  await user.click(screen.getAllByRole("button", { name: "Send note" })[0] ?? main());
  expect(main()).toHaveTextContent("Your note is saved in this preview");
});

it("reloads only the failed block", async () => {
  const { user } = await open("#case/blocks");
  await user.click(screen.getAllByRole("button", { name: "Try again" })[0] ?? main());
  expect(screen.queryByText("Sales by region could not be loaded")).toBeNull();
  expect(screen.getByText("Orders by region could not be loaded")).toBeVisible();
});

it("applies the dark style only while a case screen is open", async () => {
  const { user } = await open("#case/notice");
  await user.click(screen.getByRole("button", { name: "Dark" }));
  expect(document.documentElement.dataset.caseTheme).toBe("dark");
  await user.click(screen.getByRole("button", { name: "Ask" }));
  await screen.findByRole("heading", { name: "What would you like to know?" });
  expect(document.documentElement.dataset.caseTheme).toBeUndefined();
});
