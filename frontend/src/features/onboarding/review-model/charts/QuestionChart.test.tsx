import { render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { Schemas } from "../../../../api/client";
import { SERIES_COLOUR } from "./chartTheme";
import { QuestionChart } from "./QuestionChart";

type Card = Schemas["ReviewCard"];
type ChartOption = {
  series: { data: { value: number; itemStyle: { color: string } }[]; markLine?: { data: { xAxis: string }[] } }[];
};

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

it("uses the Loom series colour for the main data", () => {
  expect(SERIES_COLOUR).toBe("#54758b");
});

/** The series colour token, as the chart must use it. */
const BRAND = SERIES_COLOUR;

function question(chart: Card["evidence"]["chart"], options: Card["options"] = []): Card {
  return {
    id: "9a000000-0001-4000-8000-000000000001",
    kind: "question",
    section: "questions",
    title: "When is a retailer active?",
    technical_name: null,
    proposal: null,
    confidence: null,
    impact: null,
    evidence: { why: [], numbers: [], samples: [], chart, source: "data", details: {} },
    options,
    status: "needs_you",
    answered_by: null,
    review: 3,
    object_type: null,
    object_id: null,
    reject_reason: null,
    answer: null,
    answered_at: null,
    edited: false,
    waiting_for: null,
  };
}

const ACTIVITY_CHART = {
  title: "Rows per Retailer in month",
  labels: ["1 or more", "10 or more", "20 or more"],
  values: [128400, 52300, 41230],
  unit: "count",
  summary: "Two clear groups in month: 87,170 have fewer than 10 rows a month and 41,230 have 10 or more.",
};

const ACTIVITY_OPTIONS: Card["options"] = [
  { id: "o1", label: "1 or more a month", result: "128,400 of 130,000", kind: "value", suggested: false },
  { id: "o2", label: "10 or more a month", result: "52,300 of 130,000", kind: "value", suggested: false },
  { id: "o3", label: "20 or more a month", result: "41,230 of 130,000", kind: "value", suggested: true },
  { id: "other", label: "Other", result: null, kind: "other", suggested: false },
  { id: "not_used", label: "We don't use this", result: null, kind: "not_used", suggested: false },
];

describe("QuestionChart", () => {
  it("renders nothing when the card has no chart", () => {
    const { container } = render(<QuestionChart card={question(null)} />);
    expect(container).toBeEmptyDOMElement();
  });

  it("draws the distribution with its title, unit and text summary", () => {
    render(<QuestionChart card={question(ACTIVITY_CHART, ACTIVITY_OPTIONS)} />);
    const figure = screen.getByRole("figure", { name: "Rows per Retailer in month (count)" });
    expect(figure).toHaveTextContent(ACTIVITY_CHART.summary);
    expect(screen.getByTestId("echart")).toBeInTheDocument();
    const values = drawn.at(-1)?.series[0]?.data.map((d) => d.value);
    expect(values).toEqual([128400, 52300, 41230]);
  });

  it("marks each option's cut-off that matches a label of the chart", () => {
    render(<QuestionChart card={question(ACTIVITY_CHART, ACTIVITY_OPTIONS)} />);
    const marks = drawn.at(-1)?.series[0]?.markLine?.data.map((m) => m.xAxis);
    expect(marks).toEqual(["1 or more", "10 or more", "20 or more"]);
  });

  it("highlights the bars of the selected option and says so in words", () => {
    render(<QuestionChart card={question(ACTIVITY_CHART, ACTIVITY_OPTIONS)} selectedOptionId="o3" />);
    const colours = drawn.at(-1)?.series[0]?.data.map((d) => d.itemStyle.color);
    expect(colours?.[2]).toBe(BRAND);
    expect(colours?.[0]).not.toBe(BRAND);
    expect(colours?.[1]).not.toBe(BRAND);
    expect(screen.getByRole("figure")).toHaveTextContent("Highlighted: 20 or more a month.");
  });

  it("matches values listed in an option's words, not parts of other words", () => {
    const chart = { title: "Rows by Garbage flag", labels: ["N", "Y"], values: [97000, 3000], unit: "rows", summary: "3,000 of 100,000 rows (3%) are Y." };
    const options: Card["options"] = [
      { id: "o1", label: "Leave out rows marked Y", result: "97,000 of 100,000", kind: "value", suggested: true },
      { id: "keep", label: "We don't use this", result: null, kind: "not_used", suggested: false },
    ];
    render(<QuestionChart card={question(chart, options)} selectedOptionId="o1" />);
    const option = drawn.at(-1);
    expect(option?.series[0]?.markLine?.data.map((m) => m.xAxis)).toEqual(["Y"]);
    expect(option?.series[0]?.data.map((d) => d.itemStyle.color === BRAND)).toEqual([false, true]);
  });

  it("draws every bar in the brand colour and adds no marks when nothing matches", () => {
    const chart = { title: "Coil scans per month", labels: ["Oct", "Nov"], values: [3.85, 4.08], unit: "M scans", summary: "Coil scans rose 6% in November." };
    render(<QuestionChart card={question(chart, ACTIVITY_OPTIONS)} selectedOptionId="o2" />);
    const option = drawn.at(-1);
    expect(option?.series[0]?.data.every((d) => d.itemStyle.color === BRAND)).toBe(true);
    expect(option?.series[0]?.markLine).toBeUndefined();
    expect(screen.getByRole("figure")).not.toHaveTextContent("Highlighted");
  });

  it("shows only the summary when the chart has no bars", () => {
    render(<QuestionChart card={question({ summary: "Most retailers scan 1 to 5 times a month." })} />);
    expect(screen.getByText("Most retailers scan 1 to 5 times a month.")).toBeInTheDocument();
    expect(screen.queryByTestId("echart")).not.toBeInTheDocument();
  });
});
