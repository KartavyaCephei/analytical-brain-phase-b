import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { watch } from "../../../mocks/watch";
import { HomeWatch } from "./HomeWatch";

describe("HomeWatch", () => {
  it("is an empty place without data", () => {
    const { container } = render(<HomeWatch />);
    expect(container).toBeEmptyDOMElement();
  });

  it("DSH-11: shows the states and texts of the server, and pauses a rule", async () => {
    const save = vi.fn();
    render(<HomeWatch {...watch} save={save} remove={() => undefined} />);
    expect(screen.getByText("Triggered")).toBeInTheDocument();
    expect(screen.getByText("−€6,000 vs limit")).toBeInTheDocument();
    expect(screen.getByText("Measure outside its limit")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Pause Net sales · East" }));
    expect(save).toHaveBeenCalledWith(expect.objectContaining({ rule_id: "r-1", enabled: false, limit: 95000 }));
  });

  it("DSH-8: makes a new rule and deletes an old one", async () => {
    const save = vi.fn();
    const remove = vi.fn();
    render(<HomeWatch {...watch} save={save} remove={remove} />);
    await userEvent.click(screen.getByRole("button", { name: "New rule" }));
    await userEvent.selectOptions(screen.getByLabelText("Measure"), "Orders");
    await userEvent.type(screen.getByLabelText(/Threshold/), "3000");
    await userEvent.click(screen.getByRole("button", { name: "Save rule" }));
    expect(save).toHaveBeenCalledWith({
      area: "sales",
      measure: "orders",
      scope_value: null,
      above: false,
      limit: 3000,
      enabled: true,
    });
    await userEvent.click(screen.getByRole("button", { name: "Edit Net sales · East" }));
    await userEvent.click(screen.getByRole("button", { name: "Delete rule" }));
    expect(remove).toHaveBeenCalledWith("r-1");
  });
});
