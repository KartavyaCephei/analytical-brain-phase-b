import { render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { DriverBars } from "./DriverBars";

type ChartOption = { yAxis: { data: string[] }; series: { data: number[] }[] };

const drawn: ChartOption[] = [];

// jsdom cannot draw SVG charts: keep the option ECharts would get, and check that instead.
vi.mock("echarts-for-react/lib/core", () => ({
  default: ({ option }: { option: ChartOption }) => {
    drawn.push(option);
    return <div data-testid="echart" />;
  },
}));

beforeEach(() => {
  drawn.length = 0;
});

const DIMENSIONS = [
  { field_id: "f1e1d000-0015-4c3a-8d00-000000000015", name: "Product group", share: 0.21 },
  { field_id: "f1e1d000-0012-4c3a-8d00-000000000012", name: "Zone", share: 0.52 },
  { field_id: "f1e1d000-0013-4c3a-8d00-000000000013", name: "Area sales manager", share: 0.17 },
];

describe("DriverBars", () => {
  it("draws one bar per dimension, strongest first, as percentages", () => {
    render(<DriverBars metricName="Tertiary Volume" dimensions={DIMENSIONS} />);
    const option = drawn.at(-1);
    expect(option?.yAxis.data).toEqual(["Zone", "Product group", "Area sales manager"]);
    expect(option?.series[0]?.data).toEqual([52, 21, 17]);
  });

  it("says the same in a text summary", () => {
    render(<DriverBars metricName="Tertiary Volume" dimensions={DIMENSIONS} />);
    expect(screen.getByRole("figure", { name: "How much each one moves Tertiary Volume" })).toHaveTextContent(
      "Zone accounts for 52% of the ups and downs in Tertiary Volume, Product group 21% and Area sales manager 17%.",
    );
  });

  it("renders nothing without dimensions", () => {
    const { container } = render(<DriverBars metricName="Tertiary Volume" dimensions={[]} />);
    expect(container).toBeEmptyDOMElement();
  });
});
