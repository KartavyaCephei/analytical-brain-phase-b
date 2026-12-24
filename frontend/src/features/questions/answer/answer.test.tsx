import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { describe, expect, it, vi } from "vitest";
import type { Schemas } from "../../../api/client";
import { fullAnswer, november, sales } from "../../../mocks/answers";
import { bars, card, euro, reply, rowsData, table, type Card } from "../../../mocks/make";
import { server } from "../../../mocks/server";
import type { ChatTurn } from "../ask/chats";
import { AnswerTable } from "./AnswerTable";
import { csvName, csvOf } from "./csv";
import { TurnView } from "./TurnView";

function show(cards: Card[], more: Partial<Schemas["TurnResponse"]> = {}, turn: Partial<ChatTurn> = {}) {
  const actions = { ask: vi.fn(), retry: vi.fn(), clarify: vi.fn() };
  const view = render(<TurnView last turn={{ key: "k", question: "Q", response: reply(cards, more), ...turn }} actions={actions} />);
  return { user: userEvent.setup(), actions, ...view };
}
const names = (list: HTMLElement[]) => list.map((x) => x.textContent);
function texts(root: Node): string[] {
  return root.nodeType === Node.TEXT_NODE ? [root.textContent ?? ""] : [...root.childNodes].flatMap(texts);
}
const firstColumn = () => names(screen.getAllByRole("row").slice(1).map((r) => within(r).getAllByRole("cell")[0] as HTMLElement));

describe("numbers", () => {
  it("UI-1: each number on the screen is a text of the reply", () => {
    const response = fullAnswer();
    const { container } = show([], response);
    const sent = JSON.stringify(response);
    const shown = texts(container).flatMap((t) => t.match(/[€+−]?\d[\d,.]*%?/g) ?? []).filter((x) => /[€%,]/.test(x));
    expect(shown.length).toBeGreaterThan(15);
    for (const x of shown) expect(sent).toContain(x.replace(/[.,]$/, ""));
  });

  it("D-2: shows the total of the server, also when the rows do not add up to it", () => {
    show([card({ tables: [table("T", rowsData(["Region", "Net sales"], [["North", 1], ["South", 2]]), { grand_total: { "m.value": 999 }, grand_total_text: { "m.value": "€999" } })] })]);
    expect(names(screen.getAllByRole("row")).at(-1)).toBe("Total€999");
  });

  it("UI-4: an unknown value is not zero and has no bar", () => {
    const { container } = show([card({ charts: [bars("Net sales", [["North", 5], ["West", null]])] })]);
    expect(screen.getByText("Unknown")).toBeVisible();
    expect(container.querySelectorAll(".animate-qa-fill")).toHaveLength(1);
  });

  it("UI-14: an old answer without texts shows raw values and does not break", () => {
    const old = rowsData(["Region", "Net sales"], [["North", 1234.5]]);
    delete old.text;
    show([card({ tables: [table("T", old)] })]);
    expect(screen.getByText("1234.5")).toBeVisible();
  });

  it("UI-5: better and worse are said in words too", () => {
    const data = { ...rowsData(["Region", "Change"], [["North", -4], ["South", 3]]), tone: [[null, "better" as const], [null, "worse" as const]] };
    show([card({ tables: [table("T", data)] })]);
    expect(screen.getByRole("cell", { name: /^Better:\s*€-4$/ })).toBeVisible();
    expect(screen.getByRole("cell", { name: /^Worse:\s*€3$/ })).toBeVisible();
  });
});

describe("table", () => {
  it("ASK-109: sorts by the raw value, with an unknown value last in both directions", async () => {
    const user = userEvent.setup();
    render(<AnswerTable label="T" data={rowsData(["Region", "Net sales"], [["A", 9], ["B", 100], ["C", null], ["D", 20]])} />);
    expect(firstColumn()).toEqual(["A", "B", "C", "D"]);
    await user.click(screen.getByRole("button", { name: "Net sales" }));
    expect(firstColumn()).toEqual(["B", "D", "A", "C"]);
    await user.click(screen.getByRole("button", { name: "Net sales" }));
    expect(firstColumn()).toEqual(["A", "D", "B", "C"]);
    expect(screen.getByRole("columnheader", { name: "Net sales" })).toHaveAttribute("aria-sort", "ascending");
  });

  it("ASK-109: a cut table says so and its headers do not sort", () => {
    render(<AnswerTable label="T" data={rowsData(["Region", "Net sales"], sales)} truncated />);
    expect(screen.getByText("Only the first 4 rows")).toBeVisible();
    expect(within(screen.getAllByRole("row")[0] as HTMLElement).queryByRole("button")).toBeNull();
  });
});

describe("CSV (ASK-111)", () => {
  const data = {
    columns: ["d.name", "m.value"],
    column_labels: { "d.name": "Name", "m.value": "Net sales" },
    rows: [["=1+1", -5], ["+x", 1], ["-y", 2], ["@z", 3], ["\tt", 4], ['say "hi"', 5], ["North", 1200000]],
    text: [["=1+1", "-€5"], ["+x", "€1"], ["-y", "€2"], ["@z", "€3"], ["\tt", "€4"], ['say "hi"', "€5"], ["North", "€1,200,000"]],
  };
  it("guards a text that a spreadsheet would run, and keeps a negative number", () => {
    expect(csvOf(data).split("\r\n")).toEqual([
      '"Name","Net sales"', `"'=1+1","-€5"`, `"'+x","€1"`, `"'-y","€2"`, `"'@z","€3"`, `"'\tt","€4"`, '"say ""hi""","€5"', '"North","€1,200,000"',
    ]);
  });
  it("says in the file name that the table is cut", () => {
    expect(csvName("Sales: a/b", data, true)).toBe("Sales a b - first 7 rows.csv");
    expect(csvName("Sales", data, false)).toBe("Sales.csv");
  });
});

describe("card", () => {
  it("ASK-105: without a headline it shows the title of the first visual", () => {
    show([november({ headline: null })]);
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent("Net sales by region");
  });

  it("ASK-110: never shows an internal key", async () => {
    const { user, container } = show([november()]);
    await user.click(screen.getByText("How this was calculated"));
    expect(container).toHaveTextContent("The value of sold items after discounts");
    expect(container).not.toHaveTextContent(/disclosure:|internal/);
  });

  it("shows the SQL to everybody, closed until it is opened", async () => {
    const one = november();
    const { user } = show([{ ...one, how_made: { ...(one.how_made as NonNullable<Card["how_made"]>), sql: ["SELECT 1", "SELECT 2"] } }]);
    expect(screen.getByText("SELECT 1")).not.toBeVisible();
    await user.click(screen.getByText("How this was calculated"));
    await user.click(screen.getByText("SQL"));
    expect(screen.getByText("SELECT 1")).toBeVisible();
    expect(screen.getByText("SELECT 2").tagName).toBe("PRE");
  });

  it("an old answer after a loss of rights is hidden and its question stays", () => {
    const { container } = show([november()], {}, { hidden: true, question: "Net sales?" });
    expect(screen.getByText("Net sales?")).toBeVisible();
    expect(screen.getByText("You no longer have access to this answer.")).toBeVisible();
    expect(container).not.toHaveTextContent("€");
    expect(screen.queryByRole("button")).toBeNull();
  });

  it("offers the other correct charts of the server", async () => {
    const { user } = show([], fullAnswer());
    const choice = screen.getByRole("combobox", { name: "Chart type" });
    expect(names(within(choice).getAllByRole("option"))).toEqual(["Bars", "Donut"]);
    await user.selectOptions(choice, "Donut");
    expect(screen.getByRole("heading", { name: "Share of net sales by region" })).toBeVisible();
    expect(screen.getByText("€412,000 · 34.3%")).toBeVisible();
  });

  it("ASK-108: names the earlier period as dashed", () => {
    show([], fullAnswer());
    expect(screen.getByText("(dashed)").parentElement).toHaveTextContent("October");
  });

  it("a chart kind that is not drawn yet shows its table", () => {
    show([card({ charts: [{ ...bars("Net sales by region", sales), kind: "treemap" }] })]);
    expect(within(screen.getByRole("table")).getByText(euro(412000))).toBeVisible();
  });

  it("text from data is text, never HTML", () => {
    const evil = "<img src=x onerror=alert(1)>";
    const { container } = show([card({ headline: evil, narrative: evil, notes: [evil], charts: [bars("T", [[evil, 1]])] })]);
    expect(container.querySelector("img")).toBeNull();
    expect(screen.getAllByText(evil).length).toBeGreaterThan(2);
  });

  it("a card with only the required fields does not break", () => {
    show([card({ how_made: null })]);
    expect(screen.getByRole("article")).toBeVisible();
  });
});

describe("verdict (ASK-114)", () => {
  it("stores, changes and takes back, with the ids of the reply and an optional note", async () => {
    const sent: unknown[] = [];
    server.use(http.post("/api/verdict", async ({ request }) => { sent.push(await request.json()); return HttpResponse.json({ ok: true }); }));
    const one = november();
    const { user } = show([one], { turn_id: "T-1" });
    await user.click(screen.getByRole("button", { name: "Correct" }));
    await user.click(await screen.findByRole("button", { name: "Wrong", pressed: false }));
    await user.type(await screen.findByLabelText("What is wrong? (optional)"), "West is too low");
    await user.click(screen.getByRole("button", { name: "Send note" }));
    expect(await screen.findByText("Marked as wrong. Your note is saved.")).toBeVisible();
    await user.click(screen.getByRole("button", { name: "Wrong" }));
    expect(await screen.findByText("Not rated yet.")).toBeVisible();
    const base = { turn_id: "T-1", verdict_target_id: one.verdict_target_id };
    expect(sent).toEqual([
      { ...base, verdict: "correct" }, { ...base, verdict: "wrong" }, { ...base, verdict: "wrong", note: "West is too low" }, { ...base, verdict: "clear" },
    ]);
  });

  it("keeps the old state when the server refuses", async () => {
    server.use(http.post("/api/verdict", () => HttpResponse.json({ detail: "verdict_refused" }, { status: 403 })));
    const { user } = show([november()]);
    await user.click(screen.getByRole("button", { name: "Correct" }));
    expect(await screen.findByText("This answer can no longer be rated.")).toBeVisible();
    expect(screen.getByRole("button", { name: "Correct" })).toHaveAttribute("aria-pressed", "false");
  });
});

describe("question back (ASK-112)", () => {
  const back = (part: Partial<Card> = {}) =>
    card({ route: "clarify", status: "clarify", clarify_question: "Which one?", clarify_state_id: "s1", clarify_options: [{ label: "A", ir_patch: {} }, { label: "B", ir_patch: {} }], ...part });

  it("sends the chosen option, or the words of the user", async () => {
    const { user, actions } = show([back()]);
    await user.click(screen.getByRole("button", { name: "B" }));
    await user.type(screen.getByLabelText("Or say it in your own words"), "both{Enter}");
    expect(actions.clarify.mock.calls).toEqual([["s1", { index: 1, label: "B" }], ["s1", { text: "both" }]]);
  });

  it("is closed after one choice", () => {
    show([back()], {}, { answered: true });
    expect(screen.getByRole("button", { name: "A" })).toBeDisabled();
    expect(screen.getByLabelText("Or say it in your own words")).toBeDisabled();
  });

  it("closes itself at the end time", async () => {
    show([back({ clarify_expires_at: new Date(Date.now() + 150).toISOString() })]);
    expect(screen.getByRole("button", { name: "A" })).toBeEnabled();
    await waitFor(() => { expect(screen.getByRole("button", { name: "A" })).toBeDisabled(); });
    expect(screen.getByRole("status")).toHaveTextContent("This question can no longer be answered. Ask again.");
  });
});
