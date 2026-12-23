import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { describe, expect, it, vi } from "vitest";
import { Combobox, type ComboboxOption } from "./Combobox";

const OPTIONS: ComboboxOption[] = [
  { value: "transaction", detail: "3,360 rows" },
  { value: "manual", detail: "960 rows" },
  { value: "import", detail: "432 rows" },
  { value: "legacy", disabled: true, reason: "Not used since 2024." },
];

function Single({ onChange = () => undefined, freeText = true }: { onChange?: (v: string) => void; freeText?: boolean }) {
  const [value, setValue] = useState("");
  return (
    <Combobox
      label="Value"
      options={OPTIONS}
      value={value}
      allowFreeText={freeText}
      onChange={(next) => {
        setValue(next);
        onChange(next);
      }}
    />
  );
}

function Multi({ onKeyDown }: { onKeyDown?: () => void }) {
  const [value, setValue] = useState<string[]>([]);
  return (
    <div onKeyDown={onKeyDown}>
      <Combobox label="Values" multiple options={OPTIONS} value={value} onChange={setValue} />
      <output data-testid="picked">{value.join("|")}</output>
    </div>
  );
}

describe("Combobox", () => {
  it("is a labelled combobox whose list opens with the arrow key and shows each value's count", async () => {
    const user = userEvent.setup();
    render(<Single />);
    const box = screen.getByRole("combobox", { name: "Value" });
    expect(box).toHaveAttribute("aria-expanded", "false");
    await user.click(box);
    await user.keyboard("{ArrowDown}");
    expect(box).toHaveAttribute("aria-expanded", "true");
    const list = screen.getByRole("listbox", { name: "Value" });
    expect(list).toBeVisible();
    expect(screen.getByRole("option", { name: /transaction/ })).toHaveTextContent("3,360 rows");
  });

  it("chooses with the keyboard: arrows move, Enter picks, the active option is announced", async () => {
    const user = userEvent.setup();
    const onChange = vi.fn();
    render(<Single onChange={onChange} />);
    const box = screen.getByRole("combobox", { name: "Value" });
    await user.click(box);
    await user.keyboard("{ArrowDown}{ArrowDown}");
    const active = box.getAttribute("aria-activedescendant");
    expect(active).not.toBeNull();
    expect(document.getElementById(active ?? "")).toHaveTextContent("manual");
    await user.keyboard("{Enter}");
    expect(onChange).toHaveBeenLastCalledWith("manual");
    expect(box).toHaveValue("manual");
    expect(box).toHaveAttribute("aria-expanded", "false");
  });

  it("filters as you type and keeps free text that is not in the list", async () => {
    const user = userEvent.setup();
    const onChange = vi.fn();
    render(<Single onChange={onChange} />);
    const box = screen.getByRole("combobox", { name: "Value" });
    await user.type(box, "man");
    expect(screen.getAllByRole("option")).toHaveLength(1);
    await user.clear(box);
    await user.type(box, "walk-in");
    expect(onChange).toHaveBeenLastCalledWith("walk-in");
    expect(screen.getByText(/No matching values/)).toBeInTheDocument();
  });

  it("does not choose a disabled option and says why", async () => {
    const user = userEvent.setup();
    const onChange = vi.fn();
    render(<Single onChange={onChange} freeText={false} />);
    await user.click(screen.getByRole("combobox", { name: "Value" }));
    await user.keyboard("{ArrowDown}");
    const legacy = screen.getByRole("option", { name: /legacy/ });
    expect(legacy).toHaveAttribute("aria-disabled", "true");
    expect(legacy).toHaveTextContent("Not used since 2024.");
    await user.click(legacy);
    expect(onChange).not.toHaveBeenCalled();
  });

  it("multi-select: options become chips, free text is added with Enter, Backspace and the chip button remove", async () => {
    const user = userEvent.setup();
    render(<Multi />);
    const box = screen.getByRole("combobox", { name: "Values" });
    await user.click(box);
    await user.keyboard("{ArrowDown}{Enter}");
    expect(screen.getByTestId("picked")).toHaveTextContent("transaction");
    expect(screen.getByRole("listbox", { name: "Values" })).toHaveAttribute("aria-multiselectable", "true");
    expect(screen.getByRole("option", { name: /transaction/ })).toHaveAttribute("aria-selected", "true");
    await user.type(box, "walk-in{Enter}");
    expect(screen.getByTestId("picked")).toHaveTextContent("transaction|walk-in");
    expect(box).toHaveValue("");
    await user.keyboard("{Backspace}");
    expect(screen.getByTestId("picked")).toHaveTextContent(/^transaction$/);
    await user.click(screen.getByRole("button", { name: "Remove transaction" }));
    expect(screen.getByTestId("picked")).toBeEmptyDOMElement();
  });

  it("Esc closes the open list without closing the panel around it", async () => {
    const user = userEvent.setup();
    const outer = vi.fn();
    render(<Multi onKeyDown={outer} />);
    const box = screen.getByRole("combobox", { name: "Values" });
    await user.click(box);
    await user.keyboard("{ArrowDown}");
    outer.mockClear();
    await user.keyboard("{Escape}");
    expect(box).toHaveAttribute("aria-expanded", "false");
    expect(outer).not.toHaveBeenCalled();
    await user.keyboard("{Escape}");
    expect(outer).toHaveBeenCalled();
  });
});
