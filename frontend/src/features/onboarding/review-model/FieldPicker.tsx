import { Select } from "../../../components/Select";
import { useId } from "react";
import type { Schemas } from "../../../api/client";
import { datasetOf } from "./fields";

type Dataset = Schemas["ModelDataset"];

type FieldPickerProps = {
  /** "From", "Level 2"…: names both pick lists ("From table", "From column"). */
  label: string;
  datasets: readonly Dataset[];
  value: string | null;
  onChange: (fieldId: string | null) => void;
  /** Pick only from this table (e.g. every level of one set of levels). */
  tableId?: string | null;
  invalid?: boolean;
};

/** Pick a table, then one of its columns, by business names (the builders' pick list). */
export function FieldPicker({ label, datasets, value, onChange, tableId = null, invalid = false }: FieldPickerProps) {
  const tableSelect = useId();
  const columnSelect = useId();
  const chosen = datasetOf(datasets, value);
  const table = tableId !== null ? datasets.find((d) => d.id === tableId) : chosen;
  return (
    <div className="flex flex-wrap gap-2">
      {tableId === null && (
        <div className="flex min-w-40 flex-1 flex-col gap-1">
          <label htmlFor={tableSelect} className="text-xs font-medium text-text-2">
            {`${label} table`}
          </label>
          <Select
            id={tableSelect}
            value={table?.id ?? ""}
            placeholder="Choose a table"
            aria-invalid={invalid}
            options={datasets.map((d) => ({ value: d.id, label: d.name }))}
            onChange={(e) => {
              const next = datasets.find((d) => d.id === e.target.value);
              onChange(next?.fields[0]?.id ?? null);
            }}
          />
        </div>
      )}
      <div className="flex min-w-40 flex-1 flex-col gap-1">
        <label htmlFor={columnSelect} className="text-xs font-medium text-text-2">
          {`${label} column`}
        </label>
        <Select
          id={columnSelect}
          value={value ?? ""}
          placeholder="Choose a column"
          disabled={table === undefined}
          aria-invalid={invalid}
          options={(table?.fields ?? []).map((f) => ({ value: f.id, label: f.name }))}
          onChange={(e) => {
            onChange(e.target.value === "" ? null : e.target.value);
          }}
        />
      </div>
    </div>
  );
}
