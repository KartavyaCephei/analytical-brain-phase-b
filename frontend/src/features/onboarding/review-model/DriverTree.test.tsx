import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { DriverTree } from "./DriverTree";

describe("DriverTree", () => {
  it("grows one branch per part, factor and outside factor, thicker for bigger shares", () => {
    const { container } = render(
      <DriverTree
        metric="Tertiary Volume"
        parts={["Outlets", "Volume per outlet"]}
        factors={[
          { name: "Zone", share: 0.52 },
          { name: "Product group", share: 0.21 },
        ]}
        outside={["Monsoon"]}
      />,
    );
    const branches = [...container.querySelectorAll("path")];
    expect(branches).toHaveLength(5);
    const widths = branches.map((b) => Number(b.getAttribute("stroke-width")));
    // Factors: Zone (largest share) is drawn thickest.
    expect(widths[2]).toBeGreaterThan(widths[3] ?? Infinity);
    expect(screen.getByText("52%")).toBeInTheDocument();
    expect(container.querySelector("svg")).toHaveAttribute("aria-hidden", "true");
  });

  it("draws nothing when nothing drives the number yet", () => {
    const { container } = render(<DriverTree metric="Revenue" parts={[]} factors={[]} outside={[]} />);
    expect(container.querySelector("svg")).toBeNull();
  });
});
