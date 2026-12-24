import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it } from "vitest";
import { chartCases, heatmapLong, heatmapWide, scatter, stackedLong, stackedWide, treemap } from "../../../mocks/charts";
import { features } from "../shell/features";
import { scatterOption, stackedOption, treemapOption } from "./builders";
import { ChartCard } from "./ChartCard";
import type { Visual, VisualData } from "./data";
import { hasTexts, heatmapModel, scatterModel, stackedModel, treemapModel } from "./model";
import { palette } from "./options";
import { registry } from "./registry";

const open = features.charts;
afterEach(() => {
  features.charts = open;
});

const data = (v: Visual): VisualData => must(v.data);
const changed = (v: Visual, part: Partial<VisualData>, more: Partial<Visual> = {}): Visual => ({ ...v, ...more, data: { ...data(v), ...part } });
/** The same visual without the text of one cell. */
const hole = (v: Visual) => changed(v, { text: data(v).text?.map((r, i) => (i === 1 ? r.slice(0, -1) : r)) ?? null });

function show(v: Visual) {
  const { Component } = registry[v.kind as keyof typeof registry];
  return render(<Component visual={v} data={data(v)} />);
}
/** Only the table of the data has the CSV button. */
const isTable = () => screen.queryByRole("button", { name: "CSV" }) !== null && screen.queryByRole("img") === null;

/** The parts of an option that the tests read. */
type Text = (x: unknown) => string;
type Axis = { name: string; data: string[]; max: (extent: { max: number }) => number; axisLabel: { customValues: number[]; formatter: Text } };
type Item = { value: unknown };
type Built = {
  tooltip: { formatter: Text };
  xAxis: Axis;
  yAxis: Axis;
  series: { name: string; stack: string; roam: boolean; label: { formatter: Text }; data: unknown[] }[];
};
function must<T>(x: T | null | undefined): T {
  if (x === null || x === undefined) throw new Error("not there");
  return x;
}
const first = (o: Built) => must(o.series[0]);

it("the made-up cases are all drawn", () => {
  for (const c of chartCases) {
    const view = show(c.visual);
    expect(isTable(), c.id).toBe(false);
    view.unmount();
  }
});

it("a text is needed for each cell of the needed columns", () => {
  expect(hasTexts(data(treemap), [0, 1])).toBe(true);
  expect(hasTexts(data(hole(treemap)), [0, 1])).toBe(false);
  expect(hasTexts(data(hole(treemap)), [0])).toBe(true);
  expect(hasTexts({ ...data(treemap), text: null }, [0])).toBe(false);
  expect(hasTexts(data(treemap), [0, -1])).toBe(false);
  expect(hasTexts({ ...data(treemap), rows: [], text: [] }, [0])).toBe(false);
});

it("while the switch is closed the four kinds are a table", () => {
  for (const c of chartCases) {
    features.charts = false;
    const view = show(c.visual);
    expect(screen.getByRole("button", { name: "CSV" }), c.id).toBeInTheDocument();
    expect(screen.queryByRole("img"), c.id).toBeNull();
    view.unmount();
  }
});

describe("treemap", () => {
  it("has the area from the raw value and the label from the texts", () => {
    const model = must(treemapModel(treemap, data(treemap)));
    const series = first(treemapOption(model, palette()) as Built);
    expect((series.data as Item[]).map((d) => d.value)).toEqual([500, 300, 150, 50]);
    expect(series.label.formatter({ data: series.data[0] })).toBe("North\n€500\n50%");
    expect(series.roam).toBe(false);
  });

  it("has a list with every value, also for more than 6 names", () => {
    const view = show(treemap);
    expect(screen.getByRole("img", { name: treemap.title })).toBeInTheDocument();
    expect(screen.getAllByRole("listitem").map((x) => x.textContent)).toContain("West€50 · 5%");
    view.unmount();
    const names = ["a", "b", "c", "d", "e", "f", "g"];
    show(changed(treemap, { rows: names.map((n) => [n, 1]), text: names.map((n) => [n, "€1"]), share_text: names.map(() => "14%") }));
    expect(screen.getAllByRole("listitem")).toHaveLength(7);
  });

  it("escapes a name in the tooltip", () => {
    const bad = changed(treemap, { text: must(data(treemap).text).map((r) => ["<i>x</i>", must(r[1])]) });
    const option = treemapOption(must(treemapModel(bad, data(bad))), palette()) as Built;
    expect(option.tooltip.formatter({ data: first(option).data[0] })).toContain("&lt;i&gt;");
  });

  it.each([
    ["a negative value", changed(treemap, { rows: [["North", -1], ["South", 2]] })],
    ["an unknown value", changed(treemap, { rows: [["North", null], ["South", 2]] })],
    ["a cut result", changed(treemap, { truncated: true })],
    ["no share text", changed(treemap, { share_text: null })],
    ["a share text is missing", changed(treemap, { share_text: ["50%", null, "15%", "5%"] })],
    ["a text is missing", hole(treemap)],
    ["no value column", { ...treemap, measure: "m.other" }],
  ])("is a table with %s", (_, v) => {
    show(v);
    expect(isTable()).toBe(true);
  });
});

describe("heatmap", () => {
  const cells = (name: string) => within(screen.getByRole("row", { name: new RegExp("^" + name) })).getAllByRole("cell");
  const heat = (cell: HTMLElement) => cell.style.getPropertyValue("--heat");

  it("is a table with headers; a missing cell is empty, not 0", () => {
    show(heatmapLong);
    expect(screen.getAllByRole("columnheader").map((x) => x.textContent)).toEqual(["Region", "Jan 2026", "Feb 2026", "Mar 2026"]);
    expect(cells("South").map((x) => x.textContent)).toEqual(["40", "", "80"]);
    expect(heat(must(cells("South")[1]))).toBe("");
    expect(cells("East").map((x) => x.textContent)).toEqual(["30", "0", "fewer than 5"]);
    expect(screen.queryByRole("button", { name: "CSV" })).toBeNull();
    expect(screen.getByRole("region", { name: heatmapLong.title })).toHaveClass("overflow-x-auto");
  });

  it("colours by the raw value; a small group is not coloured", () => {
    show(heatmapLong);
    const [low, zero, masked] = cells("East");
    expect(parseFloat(heat(must(cells("North")[0])))).toBeGreaterThan(parseFloat(heat(must(low))));
    expect(heat(must(zero))).not.toBe("");
    expect(heat(must(masked))).toBe("");
  });

  it("reads the wide form", () => {
    show(heatmapWide);
    expect(screen.getAllByRole("columnheader").map((x) => x.textContent)).toEqual(["Region", "Online", "Store"]);
    expect(cells("South").map((x) => x.textContent)).toEqual(["40", "fewer than 5"]);
  });

  const grid = (first: number, second: number) => {
    const rows = Array.from({ length: first * second }, (_, i) => ["r" + String(Math.floor(i / second)), "c" + String(i % second), 1]);
    return changed(heatmapLong, { rows, text: rows.map((r) => r.map(String)) });
  };

  it.each([[31, 12], [12, 31]])("takes %i by %i cells", (a, b) => {
    expect(heatmapModel(grid(a, b), data(grid(a, b)))?.cells).toHaveLength(a);
  });

  it.each([
    ["32 rows", grid(32, 2)],
    ["13 by 13 cells", grid(13, 13)],
    ["a text is missing", hole(heatmapLong)],
    ["a text is missing in wide data", hole(heatmapWide)],
    ["a cut result", changed(heatmapLong, { truncated: true })],
    ["no value column", { ...heatmapWide, series: ["m.online", "m.other"] }],
    ["the same cell twice", changed(heatmapLong, { rows: [["N", "J", 1], ["N", "J", 2]], text: [["N", "J", "1"], ["N", "J", "2"]] })],
  ])("is a table with %s", (_, v) => {
    show(v);
    expect(isTable()).toBe(true);
  });
});

describe("scatter", () => {
  const option = (v: Visual) => scatterOption(must(scatterModel(v, data(v))), palette()) as Built;

  it("draws the points with two values, on the ticks of the server", () => {
    const o = option(scatter);
    expect((first(o).data as Item[]).map((d) => d.value)).toEqual([[120, 500], [80, 300], [30, 150]]);
    expect([o.xAxis.name, o.yAxis.name]).toEqual(["Orders", "Amount"]);
    expect(o.yAxis.axisLabel.customValues).toEqual([0, 250, 500]);
    expect(o.yAxis.axisLabel.formatter(250)).toBe("€250");
    expect(o.xAxis.axisLabel.formatter(7)).toBe("");
    expect(o.xAxis.max({ max: 120 })).toBe(150);
    expect(o.xAxis.max({ max: 900 })).toBe(900);
    expect(o.tooltip.formatter({ dataIndex: 1 })).toBe("<b>South</b><br>Orders: 80<br>Amount: €300");
  });

  it("escapes labels in the tooltip", () => {
    const bad = changed(scatter, { column_labels: { "m.orders": "<b>", "m.value": "A" } });
    expect(option(bad).tooltip.formatter({ dataIndex: 0 })).toContain("&lt;b&gt;: 120");
  });

  it("takes the two number columns when the server names no series", () => {
    expect(first(option({ ...scatter, series: [] })).data).toHaveLength(3);
  });

  it.each([
    ["2 points", changed(scatter, { rows: data(scatter).rows.slice(2), text: must(data(scatter).text).slice(2) })],
    ["no x ticks", { ...scatter, axis_ticks: { y: must(scatter.axis_ticks?.y) } }],
    ["no y ticks", { ...scatter, axis_ticks: { x: must(scatter.axis_ticks?.x) } }],
    ["a text is missing", hole(scatter)],
    ["a series that is not there", { ...scatter, series: ["m.orders", "m.other"] }],
  ])("is a table with %s", (_, v) => {
    show(v);
    expect(isTable()).toBe(true);
  });
});

describe("stacked columns", () => {
  const option = (v: Visual) => stackedOption(must(stackedModel(v, data(v))), palette()) as Built;

  it.each([stackedLong, stackedWide])("stacks the series: $title", (v) => {
    const o = option(v);
    expect(o.xAxis.data).toEqual(["Jan 2026", "Feb 2026", "Mar 2026"]);
    expect(o.series.map((s) => [s.name, s.stack])).toEqual([["Online", "all"], ["Store", "all"]]);
    expect(first(o).data).toEqual([200, 260, 300]);
    expect(o.yAxis.axisLabel.formatter(400)).toBe("€400");
    expect(o.yAxis.max({ max: 450 })).toBe(600);
    expect(o.yAxis.max({ max: 700 })).toBe(700);
  });

  it("says that a cell is missing, not 0", () => {
    const o = option(stackedLong);
    expect(must(o.series[1]).data).toEqual([150, null, null]);
    expect(o.tooltip.formatter([{ dataIndex: 1 }])).toBe("<b>Feb 2026</b><br>Online: €260<br>Store: missing");
    expect(o.tooltip.formatter([{ dataIndex: 2 }])).toContain("Store: fewer than 5");
  });

  it("puts the periods in the order of their dates", () => {
    const v = changed(stackedWide, { rows: [...data(stackedWide).rows].reverse(), text: [...must(data(stackedWide).text)].reverse() });
    expect(option(v).xAxis.data).toEqual(["Jan 2026", "Feb 2026", "Mar 2026"]);
  });

  it("escapes a series name", () => {
    const v = changed(stackedWide, { column_labels: { "m.online": "<b>", "m.store": "S" } });
    expect(option(v).tooltip.formatter([{ dataIndex: 0 }])).toContain("&lt;b&gt;: €200");
  });

  it("shows a total only as a text of the server", () => {
    const wide = show(stackedWide);
    expect(screen.getAllByRole("listitem").map((x) => x.textContent)).toEqual(["Online€760", "Store€270"]);
    wide.unmount();
    const long = show(stackedLong);
    expect(screen.getByText("Total: €910")).toBeInTheDocument();
    long.unmount();
    show(changed(stackedLong, { series_total_text: null }));
    expect(screen.queryByText(/Total/)).toBeNull();
  });

  const series = (n: number) => {
    const rows = Array.from({ length: n }, (_, i) => ["2026-01-01", "s" + String(i), 1]);
    return changed(stackedLong, { rows, text: rows.map((r) => r.map(String)) });
  };

  it("takes 6 series", () => {
    show(series(6));
    expect(screen.getAllByRole("listitem")).toHaveLength(6);
  });

  it.each([
    ["7 series", series(7)],
    ["no value ticks", { ...stackedLong, axis_ticks: null }],
    ["a text is missing", hole(stackedLong)],
    ["a text is missing in wide data", hole(stackedWide)],
    ["a cut result", changed(stackedLong, { truncated: true })],
    ["no value column", { ...stackedWide, series: ["m.online", "m.other"] }],
  ])("is a table with %s", (_, v) => {
    show(v);
    expect(isTable()).toBe(true);
  });
});

describe("chart list (CHT-7)", () => {
  const options = () => within(screen.getByRole("combobox", { name: "Chart type" })).getAllByRole("option").map((o) => o.textContent);

  it("is equal to the kinds of the server, in its order", () => {
    const alternatives = [{ ...heatmapLong, kind: "stacked_bar" as const }, heatmapLong];
    const view = render(<ChartCard visual={{ ...treemap, alternatives }} />);
    expect(options()).toEqual(["Treemap", "Stacked columns", "Heatmap"]);
    view.unmount();
    render(<ChartCard visual={treemap} />);
    expect(screen.queryByRole("combobox")).toBeNull();
  });

  it("can choose each of two views of the same kind", async () => {
    render(<ChartCard visual={{ ...heatmapLong, alternatives: [heatmapWide] }} />);
    expect(options()).toEqual(["Heatmap", "Heatmap 2"]);
    await userEvent.selectOptions(screen.getByRole("combobox"), "Heatmap 2");
    expect(screen.getByRole("columnheader", { name: "Online" })).toBeInTheDocument();
  });
});

it("scatter and stacked columns: every value can be read without a mouse, also of a point that is not drawn", () => {
  const { unmount } = render(<ChartCard visual={scatter} />);
  expect(within(screen.getByText("Show the values").closest("details") as HTMLElement).getByText("Unknown")).toBeInTheDocument();
  unmount();
  render(<ChartCard visual={stackedLong} />);
  expect(within(screen.getByText("Show the values").closest("details") as HTMLElement).getByText("fewer than 5")).toBeInTheDocument();
});
