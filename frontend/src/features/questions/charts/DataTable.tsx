import { AnswerTable } from "../answer/AnswerTable";
import type { Visual, VisualData } from "./data";

/** The same rows in words, for a chart whose texts are else only in the tooltip. */
export function Values(props: { visual: Visual; data: VisualData }) {
  return (
    <details className="noprint mt-3">
      <summary className="text-xs text-muted">Show the values</summary>
      <DataTable {...props} />
    </details>
  );
}

/** The rows of a chart as a table: for data that a kind cannot draw, and as a choice of the reader. */
export function DataTable({ visual, data }: { visual: Visual; data: VisualData }) {
  return <AnswerTable label={visual.title} data={data} />;
}
