import { cellText, columnLabel, type VisualData } from "../charts/data";

/** ASK-111: a text that a spreadsheet would run as a formula gets a leading '. A number keeps its minus sign. */
function guarded(data: VisualData, row: number, column: number): string {
  const text = cellText(data, row, column);
  return typeof data.rows[row]?.[column] !== "number" && /^[=+\-@\t\r\n]/.test(text) ? "'" + text : text;
}

export function csvOf(data: VisualData): string {
  const quote = (s: string) => '"' + s.replaceAll('"', '""') + '"';
  const head = data.columns.map((_, c) => quote(columnLabel(data, c)));
  const rows = data.rows.map((_, r) => data.columns.map((_, c) => quote(guarded(data, r, c))));
  return [head, ...rows].map((cells) => cells.join(",")).join("\r\n");
}

export function csvName(title: string, data: VisualData, truncated: boolean): string {
  const base = title.replace(/[\\/:*?"<>|\s]+/g, " ").trim() || "table";
  return base + (truncated ? " - first " + String(data.rows.length) + " rows" : "") + ".csv";
}

export function saveCsv(title: string, data: VisualData, truncated: boolean) {
  const link = document.createElement("a");
  link.href = URL.createObjectURL(new Blob(["\ufeff" + csvOf(data)], { type: "text/csv" }));
  link.download = csvName(title, data, truncated);
  link.click();
  setTimeout(() => {
    URL.revokeObjectURL(link.href);
  }, 500);
}
