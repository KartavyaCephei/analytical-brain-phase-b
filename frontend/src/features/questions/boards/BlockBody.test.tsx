import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { block, focusBlock, rankingBlock } from "../../../mocks/home";
import { bars, rowsData, table } from "../../../mocks/make";
import { BlockBody, Drawn, SlotBlock } from "./BlockBody";

describe("BlockResult (6.1)", () => {
  it.each(["empty", "unavailable", "no_access", "error"] as const)("shows the message of the server for %s", (status) => {
    render(<BlockBody result={block("v", "T", { status, message: "Sentence of the server." })} retry={() => undefined} />);
    expect(screen.getByText("Sentence of the server.")).toBeVisible();
    expect(screen.queryByRole("button", { name: "Try again" }) !== null).toBe(status === "error");
  });

  it("an error block of a page is tried again", async () => {
    const retry = vi.fn();
    render(<SlotBlock title="T" slot={{ result: block("v", "T", { status: "error", message: "Failed." }), retry }} />);
    await userEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(retry).toHaveBeenCalledOnce();
  });

  it("an ok block with nothing in it says so", () => {
    render(<BlockBody result={block("v", "T")} />);
    expect(screen.getByText("Nothing to show.")).toBeVisible();
  });

  it("shows the items, and a button only when the block can ask", async () => {
    const { unmount } = render(<BlockBody result={focusBlock} />);
    expect(screen.getByText("East fell by €6,000")).toBeVisible();
    expect(screen.getByText("The biggest fall over the regions.")).toBeVisible();
    expect(screen.queryByRole("button")).toBeNull();
    unmount();
    const ask = vi.fn();
    render(<BlockBody result={focusBlock} ask={ask} />);
    await userEvent.click(screen.getAllByRole("button", { name: /^Ask about this/ })[0] as HTMLElement);
    expect(ask).toHaveBeenCalledWith("Net sales in East by month");
  });

  it("SAV-13: says how many rows there are, and when the list is cut", () => {
    const { rerender } = render(<BlockBody result={{ ...rankingBlock, row_count: 4 }} />);
    expect(screen.getByText("All 4")).toBeVisible();
    rerender(<BlockBody result={{ ...rankingBlock, row_count: 900, truncated: true, table: table("T", rowsData(["A", "B"], [["x", 1], ["y", 2]])) }} />);
    expect(screen.getByText("Only the first 2 rows")).toBeVisible();
    expect(screen.queryByText(/^All /)).toBeNull();
  });

  it("shows every line under the block", () => {
    render(
      <BlockBody
        result={block("v", "T", {
          previous: { text: "10" }, fixed_period: true, filters_not_used: ["Kind"], data_as_of_text: "As of today.",
          stale_text: "Old data.", warnings: ["A warning."], notes: ["A note."], period_text: "A period",
        })}
      />,
    );
    for (const text of ["Previous period: 10", "Fixed dates", "Filter not used here: Kind", "As of today.", "Old data.", "A warning.", "A note.", "A period"])
      expect(screen.getByText(text)).toBeVisible();
  });
});

it("a small chart has the first four bars and no button; other kinds have no small form", () => {
  const rows = Array.from({ length: 14 }, (_, i): [string, number] => ["Part " + String(i + 1), i]);
  const many = bars("Parts", rows);
  const { rerender } = render(<Drawn visual={many} small />);
  expect(screen.getAllByRole("listitem")).toHaveLength(4);
  expect(screen.queryByRole("button")).toBeNull();
  rerender(<Drawn visual={{ ...many, kind: "donut" }} small />);
  expect(document.body).toHaveTextContent(/^$/);
});
