import { AnswerTable } from "../answer/AnswerTable";
import type { Visual, VisualData } from "./data";

/** The rows of a chart as a table: for a kind that is not drawn yet, and as a choice of the reader. */
export function DataTable({ visual, data }: { visual: Visual; data: VisualData }) {
  return <AnswerTable label={visual.title} data={data} />;
}
