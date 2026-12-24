import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { watch } from "../../../mocks/watch";
import { HomeWatch } from "./HomeWatch";

const nothing = () => undefined;
const [first, , hidden] = watch.rules;

describe("HomeWatch", () => {
  it("is an empty place without data", () => {
    const { container } = render(<HomeWatch />);
    expect(container).toBeEmptyDOMElement();
  });

  it("DSH-11: shows the states and texts of the server, and pauses a rule", async () => {
    const save = vi.fn();
    render(<HomeWatch {...watch} save={save} remove={nothing} />);
    expect(screen.getByText("Triggered")).toBeInTheDocument();
    expect(screen.getByText("−€6,000 vs limit")).toBeInTheDocument();
    expect(screen.getByText("Measure outside its limit")).toBeInTheDocument();
    expect(screen.getByText(/No notifications are sent/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Pause Net sales · East" }));
    expect(save).toHaveBeenCalledWith(
      { area: "sales", measure: "net_sales", scope_value: "east", above: false, limit: 95000, enabled: false },
      "r-1",
    );
  });

  it("DSH-8: makes a new rule, and deletes an old one after a question", async () => {
    const save = vi.fn();
    const remove = vi.fn();
    render(<HomeWatch {...watch} save={save} remove={remove} />);
    await userEvent.click(screen.getByRole("button", { name: "New rule" }));
    await userEvent.selectOptions(screen.getByLabelText("Measure"), "Orders");
    await userEvent.type(screen.getByLabelText(/Threshold/), "3000");
    await userEvent.click(screen.getByRole("button", { name: "Save rule" }));
    expect(save).toHaveBeenCalledWith(
      { area: "sales", measure: "orders", scope_value: null, above: false, limit: 3000, enabled: true },
      undefined,
    );
    await userEvent.click(screen.getByRole("button", { name: "Edit Net sales · East" }));
    await userEvent.click(screen.getByRole("button", { name: "Delete rule" }));
    expect(screen.getByRole("dialog", { name: "Delete this rule?" })).toBeInTheDocument();
    expect(remove).not.toHaveBeenCalled();
    await userEvent.click(screen.getByRole("button", { name: "Delete" }));
    expect(remove).toHaveBeenCalledWith("r-1");
  });

  it("the value field follows the area of the measure; the limit is sent as typed", async () => {
    const save = vi.fn();
    render(<HomeWatch {...watch} save={save} remove={nothing} />);
    await userEvent.click(screen.getByRole("button", { name: "New rule" }));
    await userEvent.selectOptions(screen.getByLabelText("Region"), "east");
    await userEvent.selectOptions(screen.getByLabelText("Measure"), "service/late_share");
    expect(screen.queryByLabelText("Region")).toBeNull();
    await userEvent.type(screen.getByLabelText("Threshold (%)"), "12");
    await userEvent.click(screen.getByRole("button", { name: "Save rule" }));
    expect(save).toHaveBeenCalledWith(
      { area: "service", measure: "late_share", scope_value: null, above: false, limit: 12, enabled: true },
      undefined,
    );
    await userEvent.click(screen.getByRole("button", { name: "New rule" }));
    expect(screen.getByLabelText("Region")).toHaveValue("");
  });

  it("refuses an empty limit and a number without an end", async () => {
    const save = vi.fn();
    render(<HomeWatch {...watch} save={save} remove={nothing} />);
    await userEvent.click(screen.getByRole("button", { name: "New rule" }));
    await userEvent.click(screen.getByRole("button", { name: "Save rule" }));
    await userEvent.type(screen.getByLabelText(/Threshold/), "1e999");
    await userEvent.click(screen.getByRole("button", { name: "Save rule" }));
    expect(save).not.toHaveBeenCalled();
  });

  it("editing: starts with the limit of the server, and clears it when the measure changes", async () => {
    render(<HomeWatch {...watch} save={nothing} remove={nothing} />);
    await userEvent.click(screen.getByRole("button", { name: "Edit Net sales · East" }));
    expect(screen.getByLabelText(/Threshold/)).toHaveValue(95000);
    expect(screen.getByLabelText("Region")).toHaveValue("east");
    await userEvent.selectOptions(screen.getByLabelText("Measure"), "Orders");
    expect(screen.getByLabelText(/Threshold/)).toHaveValue(null);
    expect(screen.getByLabelText("Region")).toHaveValue("east");
  });

  it("keeps a stored value that is no longer offered", async () => {
    const save = vi.fn();
    const rules = first ? [{ ...first, scope_value: "centre", scope_label: "Centre" }] : [];
    render(<HomeWatch {...watch} rules={rules} save={save} remove={nothing} />);
    await userEvent.click(screen.getByRole("button", { name: "Edit Net sales · Centre" }));
    expect(screen.getByRole("option", { name: "Centre" })).toHaveProperty("selected", true);
    await userEvent.click(screen.getByRole("button", { name: "Save rule" }));
    expect(save).toHaveBeenCalledWith(expect.objectContaining({ scope_value: "centre" }), "r-1");
  });

  it("keeps the stored value when its area has no choice of a value any more", async () => {
    const save = vi.fn();
    const areas = watch.options.areas.map((a) => ({ ...a, scope_label: null, scopes: [] }));
    render(<HomeWatch {...watch} options={{ ...watch.options, areas }} save={save} remove={() => undefined} />);
    await userEvent.click(screen.getByRole("button", { name: "Edit Net sales · East" }));
    expect(screen.getByRole("option", { name: "East" })).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Save rule" }));
    expect(save).toHaveBeenCalledWith(expect.objectContaining({ scope_value: "east" }), "r-1");
  });

  it("a hidden rule can only be deleted; several have different names", () => {
    const rules = hidden ? [hidden, { ...hidden, rule_id: "r-9" }] : [];
    render(<HomeWatch {...watch} rules={rules} save={nothing} remove={nothing} />);
    expect(screen.getAllByRole("heading", { name: "Not available" })).toHaveLength(2);
    expect(screen.getByRole("button", { name: "Delete unavailable rule 1" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Delete unavailable rule 2" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Edit|Pause|Resume/ })).toBeNull();
  });

  it("a rule without a scope label shows the measure only; DSH-12: a paused rule says so", () => {
    const rules = first ? [{ ...first, scope_label: null, enabled: false }] : [];
    render(<HomeWatch {...watch} rules={rules} save={nothing} remove={nothing} />);
    expect(screen.getByRole("heading", { name: "Net sales" })).toBeInTheDocument();
    expect(screen.getByText("Paused")).toBeInTheDocument();
  });

  it("without a measure there is no new rule, and the reason is said", () => {
    render(<HomeWatch {...watch} options={{ measures: [], areas: [] }} save={nothing} remove={nothing} />);
    expect(screen.getByRole("button", { name: "New rule" })).toBeDisabled();
    expect(screen.getByText("No measure is offered for a rule.")).toBeInTheDocument();
  });
});
