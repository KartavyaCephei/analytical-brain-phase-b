/**
 * The metric builder's form and the C5 metric it produces (docs/contracts/metric_def.schema.json).
 * Pure functions, never SQL. "How" options that would give wrong numbers are refused here
 * the same way the metric compiler refuses them, with the reason in plain words.
 */
import type { Schemas } from "../../../../api/client";

type Field = Schemas["ModelDatasetField"];
type Rule = Schemas["ModelRule"];
type Metric = Schemas["ModelMetric"];

export type MetricAgg = "count" | "count_distinct" | "sum" | "avg" | "min" | "max";
export type Direction = Schemas["Direction"];
export type NumberFormat = "number" | "decimal" | "percent";

export const HOW: readonly { agg: MetricAgg; label: string }[] = [
  { agg: "count", label: "Count" },
  { agg: "count_distinct", label: "Count distinct" },
  { agg: "sum", label: "Total" },
  { agg: "avg", label: "Average" },
  { agg: "min", label: "Min" },
  { agg: "max", label: "Max" },
];

export const FORMATS: readonly { value: NumberFormat; label: string }[] = [
  { value: "number", label: "1,234" },
  { value: "decimal", label: "1,234.5" },
  { value: "percent", label: "12.3%" },
];

export const DIRECTIONS: readonly { value: Direction; label: string }[] = [
  { value: "increase", label: "Yes" },
  { value: "decrease", label: "No" },
  { value: "neutral", label: "Neither" },
];

/** Spec "Non-additive columns": exactly this text. */
export const NON_ADDITIVE_TOTAL =
  "This column is already a percentage, so it can't be totalled. Build it from its parts instead.";

const KIND_WORDS: Record<Field["builder_type"], string> = {
  text: "text",
  number: "numbers",
  date: "dates",
  boolean: "yes/no values",
};

/** Why a "How" can't be used on a column (null when it can). Decided from the column's type and role, never its name. */
export function howReason(agg: MetricAgg, field: Field | undefined): string | null {
  if (field === undefined) return "Choose a column first.";
  const holds = `This column holds ${KIND_WORDS[field.builder_type]}.`;
  const isId = field.field_role === "key";
  if (agg === "sum") {
    if (field.builder_type !== "number") return `Only numbers can be totalled. ${holds}`;
    if (isId) return "This column is an ID, so totalling it means nothing. Count it instead.";
    if (field.additivity === "non_additive") return NON_ADDITIVE_TOTAL;
  }
  if (agg === "avg") {
    if (field.builder_type !== "number") return `Only numbers can be averaged. ${holds}`;
    if (isId) return "This column is an ID, so averaging it means nothing. Count it instead.";
  }
  if ((agg === "min" || agg === "max") && field.builder_type !== "number" && field.builder_type !== "date") {
    return `The lowest and highest values need numbers or dates. ${holds}`;
  }
  return null;
}

/** Only row-level "decide which records count" rules can narrow a metric (as the metric compiler). */
export function ruleReason(rule: Rule): string | null {
  const ast = rule.condition;
  const where = ast.where;
  const items = isRecord(where) ? (Array.isArray(where.all) ? where.all : Array.isArray(where.any) ? where.any : []) : [];
  const perEntity = typeof ast.entity_field_id === "string" || items.some((i) => isRecord(i) && typeof i.agg === "string");
  if (rule.rule_type !== "exclusion" || perEntity) {
    return "Only rules that decide which records count can be used here.";
  }
  return null;
}

export type SimpleDef = {
  version: 1;
  kind: "simple";
  dataset_id: string;
  field_id: string;
  agg: MetricAgg;
  rule_ids: string[];
  date_field_id: string;
  unit?: string | null;
  format?: string | null;
  desired_direction?: Direction | null;
};

export type RatioDef = {
  version: 1;
  kind: "ratio";
  numerator: SimpleDef;
  denominator: SimpleDef;
  unit: string | null;
  format: string | null;
  desired_direction: Direction | null;
};

export type MetricForm = {
  name: string;
  description: string;
  mode: "simple" | "ratio";
  datasetId: string;
  fieldId: string;
  agg: MetricAgg | "";
  ruleIds: string[];
  dateFieldId: string;
  /** Ids of the metrics divided (or a "current:" key for a part that is no longer a metric). */
  numeratorId: string;
  denominatorId: string;
  unit: string;
  format: NumberFormat;
  direction: Direction;
};

export function newMetricForm(): MetricForm {
  return {
    name: "",
    description: "",
    mode: "simple",
    datasetId: "",
    fieldId: "",
    agg: "",
    ruleIds: [],
    dateFieldId: "",
    numeratorId: "",
    denominatorId: "",
    unit: "",
    format: "number",
    direction: "increase",
  };
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

const AGGS = new Set<string>(HOW.map((h) => h.agg));

export function parseSimple(value: unknown): SimpleDef | null {
  if (!isRecord(value) || value.kind !== "simple") return null;
  const { dataset_id, field_id, agg, date_field_id } = value;
  if (typeof dataset_id !== "string" || typeof field_id !== "string" || typeof date_field_id !== "string") return null;
  if (typeof agg !== "string" || !AGGS.has(agg)) return null;
  const rules = Array.isArray(value.rule_ids) ? value.rule_ids.filter((r): r is string => typeof r === "string") : [];
  return { ...(value as SimpleDef), version: 1, kind: "simple", agg: agg as MetricAgg, rule_ids: rules };
}

/** A metric that can be one side of a division: a simple metric, with its C5 definition. */
export type Part = { id: string; label: string; def: SimpleDef };

export function partsFrom(metrics: readonly Metric[], exceptId: string | null): Part[] {
  return metrics.flatMap((m) => {
    const def = m.id === exceptId ? null : parseSimple(m.expression);
    return def === null ? [] : [{ id: m.id, label: m.display_name ?? m.name, def }];
  });
}

function sameDef(a: SimpleDef, b: SimpleDef): boolean {
  return (
    a.dataset_id === b.dataset_id &&
    a.field_id === b.field_id &&
    a.agg === b.agg &&
    a.date_field_id === b.date_field_id &&
    [...a.rule_ids].sort().join() === [...b.rule_ids].sort().join()
  );
}

/** The form for a saved metric, plus parts of a ratio that are no longer metrics of their own. */
export function fromMetric(metric: Metric, parts: readonly Part[]): { form: MetricForm; extraParts: Part[] } | null {
  const expr = metric.expression;
  const base = newMetricForm();
  const format = FORMATS.find((f) => f.value === expr.format)?.value ?? "number";
  const common = {
    ...base,
    name: metric.display_name ?? metric.name,
    description: metric.description ?? "",
    unit: metric.unit ?? (typeof expr.unit === "string" ? expr.unit : ""),
    format,
    direction: metric.desired_direction ?? "increase",
  };
  const simple = parseSimple(expr);
  if (simple !== null) {
    return {
      form: {
        ...common,
        datasetId: simple.dataset_id,
        fieldId: simple.field_id,
        agg: simple.agg,
        ruleIds: simple.rule_ids,
        dateFieldId: simple.date_field_id,
      },
      extraParts: [],
    };
  }
  if (expr.kind !== "ratio") return null;
  const top = parseSimple(expr.numerator);
  const bottom = parseSimple(expr.denominator);
  if (top === null || bottom === null) return null;
  const extraParts: Part[] = [];
  const match = (def: SimpleDef, key: string, label: string) => {
    const found = parts.find((p) => sameDef(p.def, def));
    if (found !== undefined) return found.id;
    extraParts.push({ id: key, label, def });
    return key;
  };
  return {
    form: {
      ...common,
      mode: "ratio",
      numeratorId: match(top, "current:numerator", "The current top part"),
      denominatorId: match(bottom, "current:denominator", "The current bottom part"),
    },
    extraParts,
  };
}

export type MetricErrors = {
  name: string | null;
  table: string | null;
  column: string | null;
  how: string | null;
  date: string | null;
  ratio: string | null;
};

export function validateMetric(form: MetricForm, fields: readonly Field[]): MetricErrors {
  const none: MetricErrors = { name: null, table: null, column: null, how: null, date: null, ratio: null };
  const errors = { ...none, name: form.name.trim() === "" ? "Enter a name for this metric." : null };
  if (form.mode === "ratio") {
    if (form.numeratorId === "" || form.denominatorId === "") errors.ratio = "Choose both metrics.";
    else if (form.numeratorId === form.denominatorId) errors.ratio = "Choose two different metrics.";
    return errors;
  }
  const field = fields.find((f) => f.id === form.fieldId);
  if (form.datasetId === "") errors.table = "Choose a table.";
  else if (field === undefined) errors.column = "Choose a column.";
  if (field !== undefined) {
    if (form.agg === "") errors.how = "Choose how to calculate it.";
    else errors.how = howReason(form.agg, field);
  }
  if (form.datasetId !== "" && form.dateFieldId === "") errors.date = "Choose a date column.";
  return errors;
}

export function metricValid(errors: MetricErrors): boolean {
  return Object.values(errors).every((e) => e === null);
}

/** Ready to preview: everything but the name is complete. */
export function canPreviewMetric(errors: MetricErrors): boolean {
  return metricValid({ ...errors, name: null });
}

function clean(text: string): string | null {
  const t = text.trim();
  return t === "" ? null : t;
}

/** The C5 definition of a complete form. */
export function toDefinition(form: MetricForm, parts: readonly Part[]): SimpleDef | RatioDef | null {
  const unit = clean(form.unit);
  if (form.mode === "ratio") {
    const top = parts.find((p) => p.id === form.numeratorId);
    const bottom = parts.find((p) => p.id === form.denominatorId);
    if (top === undefined || bottom === undefined) return null;
    return {
      version: 1,
      kind: "ratio",
      numerator: top.def,
      denominator: bottom.def,
      unit,
      format: form.format,
      desired_direction: form.direction,
    };
  }
  if (form.agg === "") return null;
  return {
    version: 1,
    kind: "simple",
    dataset_id: form.datasetId,
    field_id: form.fieldId,
    agg: form.agg,
    rule_ids: form.ruleIds,
    date_field_id: form.dateFieldId,
    unit,
    format: form.format,
    desired_direction: form.direction,
  };
}
