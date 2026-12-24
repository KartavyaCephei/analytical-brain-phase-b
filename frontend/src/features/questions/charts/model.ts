/** What each new kind draws. Null: the data do not fit, and the table is shown (step 18). */
import { cellText, columnLabel, isNumeric, rawNumber, seriesOf, type Series, type Visual, type VisualData } from "./data";

/** "If a text is missing, show the table": true when every row has a text of the server in each of the columns. */
export function hasTexts(data: VisualData, columns: number[]): boolean {
  return (
    data.rows.length > 0 &&
    columns.every((c) => c >= 0) &&
    data.rows.every((_, r) => columns.every((c) => typeof data.text?.[r]?.[c] === "string"))
  );
}

/** The value columns of the server; each other column is a split. */
function layout(visual: Visual, data: VisualData) {
  const values = seriesOf(visual, data);
  const all = data.columns.map((_, c) => c);
  if (values.length !== (visual.series?.length || 1) || !hasTexts(data, all)) return null;
  return { values, splits: all.filter((c) => !values.some((v) => v.column === c)) };
}

export type Tiles = { name: string; value: number; text: string; share: string }[];

export function treemapModel(visual: Visual, data: VisualData): Tiles | null {
  const found = layout(visual, data);
  const [name, ...more] = found?.splits ?? [];
  const [value, ...others] = found?.values ?? [];
  if (name === undefined || !value || more.length || others.length || data.truncated) return null;
  const tiles: Tiles = [];
  for (let r = 0; r < data.rows.length; r++) {
    const raw = rawNumber(data, r, value.column);
    const share = data.share_text?.[r];
    if (raw === null || raw < 0 || typeof share !== "string") return null;
    tiles.push({ name: cellText(data, r, name), value: raw, text: cellText(data, r, value.column), share });
  }
  return tiles.some((t) => t.value > 0) ? tiles : null;
}

export type Tick = { value: number; text: string };
export type Cell = { text: string; value: number | null };
/** `cells[row][column]` is null when the server sent no value for this pair. */
export type Matrix = {
  rowHead: string;
  colHead: string;
  rows: string[];
  cols: string[];
  cells: (Cell | null)[][];
  values: Series[];
  ticks: Tick[];
};

const isDate = (data: VisualData, column: number) => data.rows.every((r) => /^\d{4}-\d{2}/.test(String(r[column])));
const key = (data: VisualData, row: number, column: number) => String(data.rows[row]?.[column]);

/**
 * Two splits and one value (long), or one split and a column for each series (wide).
 * `time`: the date split gives the rows, in the order of the dates.
 */
function matrix(visual: Visual, data: VisualData, time: boolean): Matrix | null {
  const found = layout(visual, data);
  if (!found || data.truncated) return null;
  const { values, splits } = found;
  let [first, second] = splits;
  if (first === undefined || splits.length > 2 || (second !== undefined && values.length !== 1)) return null;
  if (time && second !== undefined && !isDate(data, first) && isDate(data, second)) [first, second] = [second, first];

  const rowAt = new Map<string, number>();
  data.rows.forEach((_, r) => {
    if (!rowAt.has(key(data, r, first))) rowAt.set(key(data, r, first), r);
  });
  const rowKeys = [...rowAt.keys()];
  if (time && isDate(data, first)) rowKeys.sort();
  const colAt = new Map<string, number>();
  if (second !== undefined)
    data.rows.forEach((_, r) => {
      if (!colAt.has(key(data, r, second))) colAt.set(key(data, r, second), r);
    });
  const colKeys = second === undefined ? values.map((v) => String(v.column)) : [...colAt.keys()];

  const cells: (Cell | null)[][] = rowKeys.map(() => colKeys.map(() => null));
  for (let r = 0; r < data.rows.length; r++) {
    const line = cells[rowKeys.indexOf(key(data, r, first))] as (Cell | null)[];
    for (const [i, v] of values.entries()) {
      const at = second === undefined ? i : colKeys.indexOf(key(data, r, second));
      if (line[at]) return null; // the same pair twice: one of them would be hidden
      line[at] = { text: cellText(data, r, v.column), value: rawNumber(data, r, v.column) };
    }
  }
  return {
    rowHead: columnLabel(data, first),
    colHead: second === undefined ? "" : columnLabel(data, second),
    rows: rowKeys.map((k) => cellText(data, rowAt.get(k) ?? 0, first)),
    cols: second === undefined ? values.map((v) => v.name) : [...colAt.values()].map((r) => cellText(data, r, second)),
    cells,
    values,
    ticks: visual.axis_ticks?.value ?? [],
  };
}

export function heatmapModel(visual: Visual, data: VisualData): Matrix | null {
  const m = matrix(visual, data, false);
  if (!m) return null;
  const [a, b] = [m.rows.length, m.cols.length];
  return (a <= 31 && b <= 12) || (a <= 12 && b <= 31) ? m : null;
}

export function stackedModel(visual: Visual, data: VisualData): Matrix | null {
  const m = matrix(visual, data, true);
  // The palette has 6 colours: with more series the legend could not tell them apart.
  return m && m.cols.length <= 6 && m.ticks.length ? m : null;
}

export type Points = {
  xName: string;
  yName: string;
  xTicks: Tick[];
  yTicks: Tick[];
  points: { name: string; x: number; y: number; xText: string; yText: string }[];
};

export function scatterModel(visual: Visual, data: VisualData): Points | null {
  const all = data.columns.map((_, c) => c);
  const ids = visual.series ?? [];
  const measures = ids.length ? ids.map((id) => data.columns.indexOf(id)) : all.filter((c) => isNumeric(data, c));
  const [x, y] = measures;
  const names = all.filter((c) => !measures.includes(c));
  const [name] = names;
  const xTicks = visual.axis_ticks?.x;
  const yTicks = visual.axis_ticks?.y;
  if (measures.length !== 2 || x === undefined || y === undefined || names.length !== 1 || name === undefined) return null;
  if (!xTicks?.length || !yTicks?.length || !hasTexts(data, [name, x, y])) return null;
  const points = data.rows.flatMap((_, r) => {
    const [a, b] = [rawNumber(data, r, x), rawNumber(data, r, y)];
    return a === null || b === null
      ? []
      : [{ name: cellText(data, r, name), x: a, y: b, xText: cellText(data, r, x), yText: cellText(data, r, y) }];
  });
  if (points.length < 3) return null;
  return { xName: columnLabel(data, x), yName: columnLabel(data, y), xTicks, yTicks, points };
}
