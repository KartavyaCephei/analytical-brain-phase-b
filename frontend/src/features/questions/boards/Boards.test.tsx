import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { board, boardResults, boards } from "../../../mocks/boards";
import { BlockBody } from "./BlockBody";
import { BoardLibrary } from "./BoardLibrary";
import { BoardPage } from "./BoardPage";

const nothing = () => undefined;
const page = {
  board,
  slots: {},
  editing: false,
  setEditing: nothing,
  back: nothing,
  togglePin: nothing,
  toggleStart: nothing,
  kinds: [{ id: "metric", label: "Metric" }],
  add: nothing,
  change: nothing,
  filters: [],
  resetFilters: nothing,
};

describe("dashboards", () => {
  it("creates a dashboard with a trimmed name and pins one", async () => {
    const create = vi.fn();
    const pin = vi.fn();
    render(<BoardLibrary boards={boards} create={create} open={nothing} edit={nothing} pin={pin} />);
    await userEvent.click(screen.getByRole("button", { name: "Pin dashboard: Regional reach" }));
    expect(pin).toHaveBeenCalledWith("b-2", true);
    await userEvent.click(screen.getByRole("button", { name: "Create dashboard" }));
    await userEvent.type(screen.getByLabelText("Dashboard name"), "  Weekly  ");
    const submit = screen.getAllByRole("button", { name: "Create dashboard" }).at(-1);
    if (submit) await userEvent.click(submit);
    expect(create).toHaveBeenCalledWith("Weekly");
  });

  it("DSH-2: moves, resizes, removes and adds blocks", async () => {
    const change = vi.fn<(tiles: (typeof board)["tiles"]) => void>();
    const add = vi.fn();
    render(<BoardPage {...page} editing change={change} add={add} />);
    await userEvent.click(screen.getAllByRole("button", { name: "Move later" })[0] as HTMLElement);
    expect(change.mock.lastCall?.[0].map((t) => t.tile_id)).toEqual(["t-2", "t-1", "t-3"]);
    await userEvent.click(screen.getAllByRole("button", { name: "Resize block" })[0] as HTMLElement);
    expect(change.mock.lastCall?.[0][0]?.wide).toBe(true);
    await userEvent.click(screen.getAllByRole("button", { name: "Remove block" })[0] as HTMLElement);
    expect(change.mock.lastCall?.[0]).toHaveLength(2);
    await userEvent.click(screen.getByRole("button", { name: "Metric" }));
    expect(add).toHaveBeenCalledWith("metric");
  });

  it("DSH-2: says that the board was loaded again after a conflict", () => {
    render(<BoardPage {...page} conflict />);
    expect(screen.getByRole("alert")).toHaveTextContent("changed elsewhere");
  });

  it("DSH-5, D-2: names an unused filter and shows the sent total", () => {
    const trend = boardResults["v-trend"];
    const ranking = boardResults["std:sales:ranking"];
    if (!trend || !ranking?.table?.data) throw new Error("mock missing");
    const { rerender } = render(<BlockBody result={trend} />);
    expect(screen.getByText("Filter not used here: Product range")).toBeInTheDocument();
    rerender(<BlockBody result={{ ...ranking, table: { ...ranking.table, grand_total_text: { "m.value": "€999" } } }} />);
    expect(screen.getByText("€999")).toBeInTheDocument();
  });

  it("SAV-4: a block without a result shows the message of the server", () => {
    render(<BlockBody result={{ view_id: "v", title: "T", subtitle: "", status: "no_access", message: "No access to this block." }} />);
    expect(screen.getByText("No access to this block.")).toBeInTheDocument();
  });
});
