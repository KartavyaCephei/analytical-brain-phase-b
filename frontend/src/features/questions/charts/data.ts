import type { Schemas } from "../../../api/client";

export type Visual = Schemas["VisualSpec"];
export type VisualData = Schemas["VisualData"];
export type Kind = Visual["kind"];
export type Tone = "better" | "worse" | "neutral";

/** The text of the server for one cell (UI-1, UI-3). An old stored answer has none: then the raw value, not formatted. */
export function cellText(data: VisualData, row: number, column: number): string {
  const text = data.text?.[row]?.[column];
  if (text !== undefined) return text;
  const raw = data.rows[row]?.[column] ?? null;
  if (raw === null) return "Unknown";
  return data.value_labels?.[data.columns[column] ?? ""]?.[String(raw)] ?? String(raw);
}

export function columnLabel(data: VisualData, column: number): string {
  const id = data.columns[column] ?? "";
  return data.column_labels?.[id] ?? id;
}

/** A raw number, for geometry and sorting only (UI-3). */
export function rawNumber(data: VisualData, row: number, column: number): number | null {
  const raw = data.rows[row]?.[column];
  return typeof raw === "number" ? raw : null;
}

/** A column with at least one number is a number column. */
export const isNumeric = (data: VisualData, column: number) => data.rows.some((r) => typeof r[column] === "number");

export type Series = { column: number; name: string; earlier: boolean };

/** The value columns of a chart, in the order of the server. The earlier period of a comparison is marked. */
export function seriesOf(visual: Visual, data: VisualData): Series[] {
  const ids = visual.series?.length ? visual.series : [visual.measure];
  return ids.flatMap((id) => {
    const column = data.columns.indexOf(id);
    return column < 0 ? [] : [{ column, name: columnLabel(data, column), earlier: id.endsWith("__baseline") }];
  });
}
