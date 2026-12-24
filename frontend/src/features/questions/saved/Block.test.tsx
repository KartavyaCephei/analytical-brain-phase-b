import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { Block } from "./Block";

describe("Block", () => {
  it("SAV-8: has its own loading and failed state with a retry", async () => {
    const retry = vi.fn();
    const { rerender } = render(<Block title="Measure" state="loading" />);
    expect(screen.getByRole("status", { name: "Loading Measure" })).toBeInTheDocument();
    rerender(<Block title="Measure" state="failed" retry={retry} />);
    expect(screen.getByRole("alert")).toHaveTextContent("Measure could not be loaded");
    expect(screen.getByRole("alert")).toHaveTextContent("The other blocks are not affected.");
    await userEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(retry).toHaveBeenCalledOnce();
    rerender(
      <Block title="Measure" state="ready">
        content
      </Block>,
    );
    expect(screen.getByText("content")).toBeInTheDocument();
  });
});
