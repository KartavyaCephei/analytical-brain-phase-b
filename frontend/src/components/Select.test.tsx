import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { describe, expect, it } from "vitest";
import { Select } from "./Select";

const options = [
  { value: "in", label: "India" },
  { value: "id", label: "Indonesia" },
  { value: "ie", label: "Ireland" },
  { value: "us", label: "United States" },
];

function Harness() {
  const [value, setValue] = useState("us");
  return (
    <>
      <Select aria-label="Country" options={options} value={value} onChange={(e) => { setValue(e.target.value); }} />
      <output>{value}</output>
    </>
  );
}

const names = () => screen.getAllByRole("option").map((o) => o.textContent);

describe("Select: type to filter", () => {
  it("narrows the list with every letter and picks with Enter", async () => {
    const user = userEvent.setup();
    render(<Harness />);
    const box = screen.getByRole("combobox", { name: "Country" });
    expect(box).toHaveValue("United States");

    await user.click(box);
    expect(names()).toHaveLength(4);
    await user.keyboard("ind");
    expect(names()).toEqual(["India", "Indonesia"]);
    expect(screen.getByText("2 of 4")).toBeInTheDocument();
    await user.keyboard("o");
    expect(names()).toEqual(["Indonesia"]);
    await user.keyboard("{Enter}");
    expect(screen.getByRole("status")).toHaveTextContent("id");
    expect(box).toHaveValue("Indonesia");
  });

  it("never keeps typed text that is not a choice", async () => {
    const user = userEvent.setup();
    render(<Harness />);
    const box = screen.getByRole("combobox", { name: "Country" });
    await user.click(box);
    await user.keyboard("zzz");
    expect(screen.getByText("No matching values.")).toBeInTheDocument();
    await user.tab();
    expect(box).toHaveValue("United States");
    expect(screen.getByRole("status")).toHaveTextContent("us");
  });
});
