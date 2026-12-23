import { Lock, Trash2 } from "lucide-react";
import { useId } from "react";
import { useColumnValues } from "../../../../api/builders";
import { Combobox, type ComboboxOption } from "../../../../components/Combobox";
import type { FieldControl } from "../../../../components/FormField";
import { Select } from "../../../../components/Select";
import { TextInput } from "../../../../components/TextInput";
import {
  AGG_LABEL,
  operatorsFor,
  valueKind,
  valueType,
  type Agg,
  type ConditionDraft,
  type DatasetField,
  type Op,
} from "./ruleModel";

type ConditionRowProps = {
  label: string;
  cond: ConditionDraft;
  fields: readonly DatasetField[];
  /** "Number of / total of / average of" (top-level conditions; they need a "for each" column). */
  allowCalculations: boolean;
  /** Shown once the user has tried to save. */
  error: string | null;
  onChange: (next: ConditionDraft) => void;
  onRemove: () => void;
  removeLabel: string;
};

const CALC_OPTIONS = [
  { value: "", label: "Each value" },
  ...(Object.keys(AGG_LABEL) as Agg[]).map((agg) => ({ value: agg, label: AGG_LABEL[agg] })),
];

function control(id: string, describedBy: string | undefined, invalid: boolean): FieldControl {
  return { id, describedBy, invalid };
}

/** Top real values of a text column, for the value pick list (none for personal data). */
function useValueOptions(field: DatasetField | undefined, wanted: boolean) {
  const personal = field?.personal_data === true;
  const columnId = wanted && !personal && field?.column_id != null ? field.column_id : null;
  const values = useColumnValues(columnId);
  const masked = personal || values.data?.masked === true;
  const options: ComboboxOption[] = masked
    ? []
    : (values.data?.items ?? [])
        .filter((v): v is { value: string; count: number } => v.value !== null && v.value !== "")
        .map((v) => ({ value: v.value, detail: `${new Intl.NumberFormat().format(v.count)} rows` }));
  return { options, masked, loading: columnId !== null && values.isPending };
}

/** One condition: [calculation] [column] [comparison] [value] [remove]. Never SQL. */
export function ConditionRow({ label, cond, fields, allowCalculations, error, onChange, onRemove, removeLabel }: ConditionRowProps) {
  const id = useId();
  const errorId = `${id}-error`;
  const invalid = error !== null;
  const described = invalid ? errorId : undefined;
  const field = fields.find((f) => f.id === cond.fieldId);
  const type = valueType(cond, field);
  const ops = operatorsFor(cond, field);
  const kind = valueKind(cond.op);
  const pickList = cond.agg === "" && type === "text" && (kind === "single" || kind === "list") && cond.op !== "contains";
  const values = useValueOptions(field, pickList);

  const columnChoices = fields.filter((f) => cond.agg === "" || cond.agg === "count" || f.builder_type === "number");

  const setField = (fieldId: string) => {
    const next = fields.find((f) => f.id === fieldId);
    const nextOps = operatorsFor(cond, next).map((o) => o.op);
    const op = cond.op !== "" && nextOps.includes(cond.op) ? cond.op : "";
    onChange({ ...cond, fieldId, op, value: "", value2: "", values: [] });
  };

  const setAgg = (agg: Agg | "") => {
    const keepField = agg === "" || agg === "count" || field?.builder_type === "number";
    const draft = { ...cond, agg, fieldId: keepField ? cond.fieldId : "" };
    const nextOps = operatorsFor(draft, keepField ? field : undefined).map((o) => o.op);
    const op = cond.op !== "" && nextOps.includes(cond.op) ? cond.op : "";
    onChange({ ...draft, op, value: "", value2: "", values: [] });
  };

  const setOp = (op: Op | "") => {
    const sameShape = valueKind(op) === valueKind(cond.op);
    onChange(sameShape ? { ...cond, op } : { ...cond, op, value: "", value2: "", values: [] });
  };

  const valueInput = () => {
    if (type === null || kind === "none") return null;
    if (kind === "list") {
      return (
        <Combobox
          label="Values"
          multiple
          options={values.options}
          loading={values.loading}
          value={cond.values}
          invalid={invalid}
          {...(described === undefined ? {} : { describedBy: described })}
          placeholder={type === "number" ? "Type a number, press Enter" : "Choose or type values"}
          onChange={(next) => {
            onChange({ ...cond, values: next });
          }}
        />
      );
    }
    if (type === "boolean") {
      return (
        <Select
          control={control(`${id}-value`, described, invalid)}
          aria-label="Value"
          placeholder="Choose…"
          options={[
            { value: "true", label: "Yes" },
            { value: "false", label: "No" },
          ]}
          value={cond.value}
          onChange={(e) => {
            onChange({ ...cond, value: e.target.value });
          }}
        />
      );
    }
    if (kind === "range") {
      const inputType = type === "date" ? "date" : "text";
      return (
        <div className="flex items-center gap-2">
          <TextInput
            control={control(`${id}-from`, described, invalid)}
            aria-label="From"
            type={inputType}
            inputMode={type === "number" ? "decimal" : undefined}
            value={cond.value}
            onChange={(e) => {
              onChange({ ...cond, value: e.target.value });
            }}
          />
          <span className="text-sm text-muted">and</span>
          <TextInput
            control={control(`${id}-to`, described, invalid)}
            aria-label="To"
            type={inputType}
            inputMode={type === "number" ? "decimal" : undefined}
            value={cond.value2}
            onChange={(e) => {
              onChange({ ...cond, value2: e.target.value });
            }}
          />
        </div>
      );
    }
    if (kind === "days") {
      return (
        <div className="flex items-center gap-2">
          <TextInput
            control={control(`${id}-days`, described, invalid)}
            aria-label="Days"
            inputMode="numeric"
            className="w-24"
            value={cond.value}
            onChange={(e) => {
              onChange({ ...cond, value: e.target.value });
            }}
          />
          <span className="text-sm text-muted">days</span>
        </div>
      );
    }
    if (pickList) {
      return (
        <Combobox
          label="Value"
          options={values.options}
          loading={values.loading}
          value={cond.value}
          invalid={invalid}
          {...(described === undefined ? {} : { describedBy: described })}
          placeholder={values.masked ? "Type the exact value" : "Choose or type a value"}
          onChange={(next) => {
            onChange({ ...cond, value: next });
          }}
        />
      );
    }
    return (
      <TextInput
        control={control(`${id}-value`, described, invalid)}
        aria-label="Value"
        type={type === "date" ? "date" : "text"}
        inputMode={type === "number" ? "decimal" : undefined}
        placeholder={type === "number" ? "e.g. 20" : "Type a value"}
        value={cond.value}
        onChange={(e) => {
          onChange({ ...cond, value: e.target.value });
        }}
      />
    );
  };

  return (
    <div
      role="group"
      aria-label={label}
      data-invalid={invalid || undefined}
      className={`flex flex-col gap-2 rounded-card border p-3 ${invalid ? "border-err bg-err-bg/40" : "border-border bg-surface"}`}
    >
      <div className="flex flex-wrap items-start gap-2">
        {allowCalculations && (
          <Select
            className="w-32 shrink-0"
            control={control(`${id}-calc`, undefined, false)}
            aria-label="Calculation"
            options={CALC_OPTIONS}
            value={cond.agg}
            onChange={(e) => {
              setAgg(e.target.value as Agg | "");
            }}
          />
        )}
        <Select
          className="min-w-[10rem] flex-1"
          control={control(`${id}-column`, described, invalid && cond.fieldId === "")}
          aria-label="Column"
          placeholder="Choose a column…"
          options={columnChoices.map((f) => ({ value: f.id, label: f.name }))}
          value={cond.fieldId}
          onChange={(e) => {
            setField(e.target.value);
          }}
        />
        <Select
          className="w-48 shrink-0"
          control={control(`${id}-op`, described, invalid && cond.fieldId !== "" && cond.op === "")}
          aria-label="Comparison"
          placeholder="Choose…"
          disabled={ops.length === 0}
          options={ops.map((o) => ({ value: o.op, label: o.label }))}
          value={cond.op}
          onChange={(e) => {
            setOp(e.target.value as Op | "");
          }}
        />
        <div className="min-w-[12rem] flex-[1.4]">{valueInput()}</div>
        <button
          type="button"
          aria-label={removeLabel}
          onClick={onRemove}
          className="mt-1 rounded-card p-2 text-muted transition-colors duration-150 hover:bg-hover hover:text-err focus-visible:outline-2 focus-visible:outline-brand"
        >
          <Trash2 aria-hidden="true" className="size-4" strokeWidth={1.75} />
        </button>
      </div>
      {pickList && values.masked && (
        <p className="flex items-center gap-1.5 text-xs text-muted">
          <Lock aria-hidden="true" className="size-3.5" strokeWidth={1.75} />
          Values are hidden because this column holds personal data. Type the exact value.
        </p>
      )}
      <p id={errorId} aria-live="polite" className="text-sm text-err empty:hidden">
        {error ?? ""}
      </p>
    </div>
  );
}
