import type { Schemas } from "../../../api/client";

type Dataset = Schemas["ModelDataset"];

/** The table a column (field id) belongs to, or undefined. */
export function datasetOf(datasets: readonly Dataset[], fieldId: string | null): Dataset | undefined {
  if (fieldId === null) return undefined;
  return datasets.find((d) => d.fields.some((f) => f.id === fieldId));
}
