import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { progressLines } from "../../../mocks/progress";
import { Progress } from "./Progress";

describe("Progress", () => {
  it("PRG-8: without lines shows one calm line and no step", () => {
    render(<Progress />);
    expect(screen.getByRole("status")).toHaveTextContent("Preparing your answer…");
    expect(screen.queryByText("/ 4")).toBeNull();
  });

  it("PRG-8: the phase follows the lines", () => {
    const { rerender } = render(<Progress lines={progressLines.slice(0, 2)} />);
    expect(screen.getByRole("status")).toHaveTextContent("Reading your question");
    expect(screen.getByText("Region")).toBeInTheDocument();
    rerender(<Progress lines={progressLines.slice(0, 3)} />);
    expect(screen.getByRole("status")).toHaveTextContent("Matching records2 / 4");
    expect(screen.getByText("€395,000")).toBeInTheDocument();
    rerender(<Progress lines={progressLines} />);
    expect(screen.getByRole("status")).toHaveTextContent("Checking totals4 / 4");
    expect(screen.getByText("Net sales €412,000 matches the rows")).toBeInTheDocument();
  });
});
