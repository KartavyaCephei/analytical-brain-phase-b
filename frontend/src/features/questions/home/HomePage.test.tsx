import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { focusBlock, kpiBlocks, mainBlock } from "../../../mocks/home";
import { HomePage, type HomeProps } from "./HomePage";

const nothing = () => undefined;
const props: HomeProps = {
  dateText: "24 December 2026",
  areaLabel: "Sales",
  periods: [7, 30, 90],
  period: 30,
  setPeriod: nothing,
  ask: nothing,
  openAsk: nothing,
  openBoard: nothing,
  openBoards: nothing,
};

describe("HomePage", () => {
  it("HOM-8: says that the page is not set up, and shows no empty section", () => {
    render(<HomePage {...props} />);
    expect(screen.getByText("This page is not set up yet")).toBeInTheDocument();
    expect(screen.queryByText("In focus")).toBeNull();
    expect(screen.queryByText("On your desk")).toBeNull();
  });

  it("HOM-5: a click in focus asks the question of the server; one failed block leaves the others", async () => {
    const ask = vi.fn();
    const setPeriod = vi.fn();
    render(
      <HomePage
        {...props}
        ask={ask}
        setPeriod={setPeriod}
        focus={{ result: focusBlock }}
        kpis={[...kpiBlocks.slice(0, 1).map((result) => ({ result })), { failed: true }]}
      />,
    );
    expect(screen.getByText("3,240")).toBeInTheDocument();
    expect(screen.getByRole("alert")).toHaveTextContent("could not be loaded");
    await userEvent.click(screen.getByRole("button", { name: /East fell/ }));
    expect(ask).toHaveBeenCalledWith("Net sales in East by month");
    await userEvent.selectOptions(screen.getByLabelText("Period"), "7 days");
    expect(setPeriod).toHaveBeenCalledWith(7);
  });
});

it("the lines about the data stand under the main block and under focus too", () => {
  const late = { stale_text: "Late data.", warnings: ["A known problem."] };
  render(<HomePage {...props} main={{ splitLabel: "Channel", result: { ...mainBlock, ...late } }} focus={{ result: { ...focusBlock, ...late } }} />);
  expect(screen.getAllByText("Late data.")).toHaveLength(2);
  expect(screen.getAllByText("A known problem.")).toHaveLength(2);
});
