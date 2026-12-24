import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { conversations } from "../../../mocks/history";
import { Conversations } from "./Conversations";
import { HistoryRail } from "./HistoryRail";

const props = {
  search: "",
  setSearch: () => undefined,
  savedOnly: false,
  setSavedOnly: () => undefined,
  open: () => undefined,
  toggleSaved: () => undefined,
  newQuestion: () => undefined,
  loadMore: () => undefined,
};

describe("history", () => {
  it("opens another conversation from the rail, not the current one", async () => {
    const open = vi.fn();
    render(<HistoryRail items={conversations.items} current="c-1" open={open} find={() => undefined} openAll={() => undefined} />);
    await userEvent.click(screen.getByRole("button", { name: /net sales by region/ }));
    await userEvent.click(screen.getByRole("button", { name: /North region/ }));
    expect(open.mock.calls).toEqual([["c-2"]]);
  });

  it("CNV-8: lists the sent texts and reports the bookmark and the search", async () => {
    const toggleSaved = vi.fn();
    const setSearch = vi.fn();
    render(<Conversations {...props} list={conversations} toggleSaved={toggleSaved} setSearch={setSearch} />);
    expect(screen.getByText("All regions · Net sales · €412,000")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: /^Save conversation: How many/ }));
    expect(toggleSaved).toHaveBeenCalledWith(conversations.items?.[1]);
    await userEvent.type(screen.getByLabelText("Search conversations"), "a");
    expect(setSearch).toHaveBeenCalledWith("a");
  });

  it("has a loading state and an empty state", () => {
    const { rerender } = render(<Conversations {...props} />);
    expect(screen.getByRole("status")).toHaveTextContent("Loading conversations…");
    rerender(<Conversations {...props} list={{ items: [] }} />);
    expect(screen.getByText("No matching conversations.")).toBeInTheDocument();
  });
});
