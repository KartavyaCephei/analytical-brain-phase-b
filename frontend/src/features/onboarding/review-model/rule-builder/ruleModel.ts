/**
 * The rule builder's form and the C5 rule it produces (docs/contracts/rule_ast.schema.json).
 * Pure functions: the form never holds or makes SQL; values become bound parameters on the
 * server. Limits follow the rule compiler: at most 2 levels of ALL/ANY groups, and
 * "number of / total of / average of" only in the top ALL group, with a "for each" column.
 */
import type { Schemas } from "../../../../api/client";

export type Dataset = Schemas["ModelDataset"];
export type DatasetField = Schemas["ModelDatasetField"];
export type BuilderType = DatasetField["builder_type"];

export type Op =
  | "eq"
  | "ne"
  | "gt"
  | "ge"
  | "lt"
  | "le"
  | "between"
  | "in"
  | "not_in"
  | "contains"
  | "is_empty"
  | "before"
  | "after"
  | "in_last_days";
export type Agg = "count" | "sum" | "avg";
export type Mode = "all" | "any";
export type RuleKind = "exclusion" | "classification" | "threshold";
export type Per = "month" | "quarter" | "year";

type OpChoice = { op: Op; label: string };

const NUMBER_OPS: readonly OpChoice[] = [
  { op: "eq", label: "is (=)" },
  { op: "ne", label: "is not (≠)" },
  { op: "gt", label: "is more than (>)" },
  { op: "ge", label: "is at least (≥)" },
  { op: "lt", label: "is less than (<)" },
  { op: "le", label: "is at most (≤)" },
  { op: "between", label: "is between" },
];

/** The comparisons offered for each kind of column (spec: Operator list). */
export const OPERATORS: Record<BuilderType, readonly OpChoice[]> = {
  text: [
    { op: "eq", label: "is" },
    { op: "ne", label: "is not" },
    { op: "in", label: "is one of" },
    { op: "contains", label: "contains" },
    { op: "is_empty", label: "is empty" },
  ],
  number: NUMBER_OPS,
  date: [
    { op: "before", label: "is before" },
    { op: "after", label: "is after" },
    { op: "between", label: "is between" },
    { op: "in_last_days", label: "is in the last … days" },
  ],
  boolean: [
    { op: "eq", label: "is" },
    { op: "ne", label: "is not" },
    { op: "is_empty", label: "is empty" },
  ],
};

export const AGG_LABEL: Record<Agg, string> = { count: "Number of", sum: "Total of", avg: "Average of" };

export const RULE_KINDS: readonly { kind: RuleKind; label: string; example: string }[] = [
  { kind: "exclusion", label: "Decide which records count", example: "e.g. ignore junk scans" },
  { kind: "classification", label: "Put records into groups", example: "e.g. active / inactive, size bands" },
  { kind: "threshold", label: "Define a term", example: "e.g. a word your team uses for some records" },
];

export type ConditionDraft = {
  kind: "condition";
  key: string;
  /** "" = the column's own value (no calculation). */
  agg: Agg | "";
  fieldId: string;
  op: Op | "";
  value: string;
  /** The upper end of "is between". */
  value2: string;
  /** "is one of". */
  values: string[];
};

export type GroupDraft = { kind: "group"; key: string; mode: Mode; conditions: ConditionDraft[] };

export type RuleForm = {
  name: string;
  description: string;
  ruleKind: RuleKind;
  datasetId: string;
  /** "For each": "" = each record. */
  entityFieldId: string;
  per: Per | "";
  dateFieldId: string;
  mode: Mode;
  items: (ConditionDraft | GroupDraft)[];
  matchLabel: string;
  otherLabel: string;
};

let keySeq = 0;
export function newKey(): string {
  keySeq += 1;
  return `k${String(keySeq)}`;
}

export function emptyCondition(): ConditionDraft {
  return { kind: "condition", key: newKey(), agg: "", fieldId: "", op: "", value: "", value2: "", values: [] };
}

export function emptyGroup(mode: Mode): GroupDraft {
  return { kind: "group", key: newKey(), mode, conditions: [emptyCondition()] };
}

export function newRuleForm(datasetId: string): RuleForm {
  return {
    name: "",
    description: "",
    ruleKind: "exclusion",
    datasetId,
    entityFieldId: "",
    per: "",
    dateFieldId: "",
    mode: "all",
    items: [emptyCondition()],
    matchLabel: "",
    otherLabel: "",
  };
}

/** The type a condition's value is checked against: calculations are always numbers. */
export function valueType(cond: ConditionDraft, field: DatasetField | undefined): BuilderType | null {
  if (cond.agg !== "") return "number";
  return field?.builder_type ?? null;
}

export function operatorsFor(cond: ConditionDraft, field: DatasetField | undefined): readonly OpChoice[] {
  const type = valueType(cond, field);
  if (type === null) return [];
  return cond.agg !== "" ? NUMBER_OPS : OPERATORS[type];
}

/** Which value input a condition needs. */
export type ValueKind = "none" | "list" | "range" | "days" | "single";

export function valueKind(op: Op | ""): ValueKind {
  if (op === "" || op === "is_empty") return "none";
  if (op === "in" || op === "not_in") return "list";
  if (op === "between") return "range";
  if (op === "in_last_days") return "days";
  return "single";
}

const NUMBER = /^-?\d+(\.\d+)?$/;
const DATE = /^\d{4}-\d{2}-\d{2}$/;

function typeError(type: BuilderType, text: string): string | null {
  const v = text.trim();
  if (v === "") return "Choose a value.";
  if (type === "number" && !NUMBER.test(v)) return "Enter a number.";
  if (type === "date" && !DATE.test(v)) return "Enter a date.";
  if (type === "boolean" && v !== "true" && v !== "false") return "Choose Yes or No.";
  return null;
}

/** What is missing or wrong in one condition, in plain words (null when it's complete). */
export function conditionError(cond: ConditionDraft, field: DatasetField | undefined): string | null {
  if (cond.fieldId === "" || field === undefined) return "Choose a column.";
  const type = valueType(cond, field);
  if (type === null) return "Choose a column.";
  if (cond.agg !== "" && cond.agg !== "count" && field.builder_type !== "number") {
    return `${AGG_LABEL[cond.agg]} needs a number column.`;
  }
  if (cond.op === "") return "Choose how to compare.";
  switch (valueKind(cond.op)) {
    case "none":
      return null;
    case "list": {
      if (cond.values.length === 0) return "Choose at least one value.";
      const bad = cond.values.map((v) => typeError(type, v)).find((e) => e !== null);
      return bad ?? null;
    }
    case "range": {
      const bad = typeError(type, cond.value) ?? typeError(type, cond.value2);
      if (bad !== null) return bad;
      const low = type === "number" ? Number(cond.value) : cond.value;
      const high = type === "number" ? Number(cond.value2) : cond.value2;
      return low > high ? "The first value must not be larger than the second." : null;
    }
    case "days":
      return /^[1-9]\d*$/.test(cond.value.trim()) ? null : "Enter a whole number of days.";
    case "single":
      return typeError(type, cond.value);
  }
}

export type FormErrors = {
  name: string | null;
  conditions: string | null;
  setup: string | null;
  matchLabel: string | null;
  rows: Map<string, string>;
};

export function fieldsById(dataset: Dataset | undefined): Map<string, DatasetField> {
  return new Map((dataset?.fields ?? []).map((f) => [f.id, f]));
}

function allConditions(form: RuleForm): ConditionDraft[] {
  return form.items.flatMap((i) => (i.kind === "group" ? i.conditions : [i]));
}

export function hasCalculations(form: RuleForm): boolean {
  return form.items.some((i) => i.kind === "condition" && i.agg !== "");
}

/** Everything that stops the rule from being saved (and previewed). */
export function validate(form: RuleForm, dataset: Dataset | undefined): FormErrors {
  const fields = fieldsById(dataset);
  const rows = new Map<string, string>();
  for (const cond of allConditions(form)) {
    const error = conditionError(cond, fields.get(cond.fieldId));
    if (error !== null) rows.set(cond.key, error);
  }
  const conditions = allConditions(form).length === 0 ? "Add at least one condition." : null;
  let setup: string | null = null;
  if (dataset === undefined) setup = "Choose the table this rule applies to.";
  else if (form.per !== "" && form.dateFieldId === "") setup = "Choose the date column for the period.";
  else if (hasCalculations(form) && form.entityFieldId === "") {
    setup = "Choose what to count for each (for example a customer) to use number of, total of or average of.";
  } else if (hasCalculations(form) && form.mode !== "all") {
    setup = "Number of, total of and average of only work when ALL of the conditions must be true.";
  }
  const grouped = form.ruleKind !== "exclusion";
  return {
    name: form.name.trim() === "" ? "Enter a name for this rule." : null,
    conditions,
    setup,
    matchLabel: grouped && form.matchLabel.trim() === "" ? "Name the group of matching records." : null,
    rows,
  };
}

export function isValid(errors: FormErrors): boolean {
  return errors.name === null && errors.conditions === null && errors.setup === null && errors.matchLabel === null && errors.rows.size === 0;
}

/** Ready to preview: everything but the name and labels is complete. */
export function canPreview(errors: FormErrors): boolean {
  return errors.conditions === null && errors.setup === null && errors.rows.size === 0;
}

/* ------------------------------------------------------------------ to C5 */

export type C5Condition = { field_id: string; op: Op; value?: unknown; agg?: Agg };
export type C5Group = { all: (C5Condition | C5Group)[] } | { any: (C5Condition | C5Group)[] };
export type RuleAst = {
  version: 1;
  dataset_id: string;
  rule_type: RuleKind;
  per: Per | null;
  entity_field_id: string | null;
  date_field_id: string | null;
  where: C5Group;
};

function typed(type: BuilderType, text: string): string | number {
  const v = text.trim();
  return type === "number" ? Number(v) : v;
}

function toCondition(cond: ConditionDraft, field: DatasetField): C5Condition {
  const type = valueType(cond, field) ?? "text";
  const op = cond.op === "" ? "eq" : cond.op;
  const out: C5Condition = { field_id: field.id, op };
  switch (valueKind(op)) {
    case "none":
      break;
    case "list":
      out.value = cond.values.map((v) => typed(type, v));
      break;
    case "range":
      out.value = [typed(type, cond.value), typed(type, cond.value2)];
      break;
    case "days":
      out.value = Number(cond.value.trim());
      break;
    case "single":
      out.value = typed(type, cond.value);
      break;
  }
  if (cond.agg !== "") out.agg = cond.agg;
  return out;
}

function group(mode: Mode, items: (C5Condition | C5Group)[]): C5Group {
  return mode === "all" ? { all: items } : { any: items };
}

/** The C5 rule for a complete form. */
export function toAst(form: RuleForm, dataset: Dataset): RuleAst {
  const fields = fieldsById(dataset);
  const condition = (c: ConditionDraft): C5Condition[] => {
    const field = fields.get(c.fieldId);
    return field === undefined ? [] : [toCondition(c, field)];
  };
  const items = form.items.flatMap((item): (C5Condition | C5Group)[] =>
    item.kind === "group" ? (item.conditions.length === 0 ? [] : [group(item.mode, item.conditions.flatMap(condition))]) : condition(item),
  );
  return {
    version: 1,
    dataset_id: dataset.id,
    rule_type: form.ruleKind,
    per: form.per === "" ? null : form.per,
    entity_field_id: form.entityFieldId === "" ? null : form.entityFieldId,
    date_field_id: form.per === "" || form.dateFieldId === "" ? null : form.dateFieldId,
    where: group(form.mode, items),
  };
}

export function timeScope(form: RuleForm): Schemas["TimeScope"] {
  return form.per === "" ? "none" : `per_${form.per}`;
}

/** What matching (and other) records are called, for groups and terms; null for exclusions. */
export function output(form: RuleForm): { match: string; else: string } | null {
  if (form.ruleKind === "exclusion") return null;
  return { match: form.matchLabel.trim(), else: form.otherLabel.trim() };
}

/* ------------------------------------------------------------------ from C5 */

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function text(value: unknown): string {
  return typeof value === "string" || typeof value === "number" || typeof value === "boolean" ? String(value) : "";
}

const OPS = new Set<string>(["eq", "ne", "gt", "ge", "lt", "le", "between", "in", "not_in", "contains", "is_empty", "before", "after", "in_last_days"]);
const AGGS = new Set<string>(["count", "sum", "avg"]);

function fromCondition(value: Record<string, unknown>): ConditionDraft | null {
  const op = value.op;
  if (typeof value.field_id !== "string" || typeof op !== "string" || !OPS.has(op)) return null;
  const agg = typeof value.agg === "string" && AGGS.has(value.agg) ? (value.agg as Agg) : "";
  const cond: ConditionDraft = { ...emptyCondition(), fieldId: value.field_id, op: op as Op, agg };
  const v = value.value;
  if (Array.isArray(v)) {
    if (op === "between") {
      cond.value = text(v[0]);
      cond.value2 = text(v[1]);
    } else {
      cond.values = v.map(text);
    }
  } else {
    cond.value = text(v);
  }
  return cond;
}

function readGroup(value: unknown): { mode: Mode; items: unknown[] } | null {
  if (!isRecord(value)) return null;
  if (Array.isArray(value.all)) return { mode: "all", items: value.all };
  if (Array.isArray(value.any)) return { mode: "any", items: value.any };
  return null;
}

/** The form for a saved rule; null when the rule can't be shown in the builder. */
export function fromRule(rule: Schemas["ModelRule"]): RuleForm | null {
  const ast = rule.condition;
  const top = readGroup(ast.where);
  if (top === null) return null;
  const items: (ConditionDraft | GroupDraft)[] = [];
  for (const item of top.items) {
    const nested = readGroup(item);
    if (nested !== null) {
      const conditions: ConditionDraft[] = [];
      for (const inner of nested.items) {
        const cond = isRecord(inner) ? fromCondition(inner) : null;
        if (cond === null) return null;
        conditions.push(cond);
      }
      items.push({ kind: "group", key: newKey(), mode: nested.mode, conditions });
      continue;
    }
    const cond = isRecord(item) ? fromCondition(item) : null;
    if (cond === null) return null;
    items.push(cond);
  }
  const kind: RuleKind =
    rule.rule_type === "classification" || rule.rule_type === "threshold" ? rule.rule_type : "exclusion";
  const per = ast.per === "month" || ast.per === "quarter" || ast.per === "year" ? ast.per : "";
  const out = isRecord(rule.output) ? rule.output : {};
  return {
    name: rule.name,
    description: rule.description,
    ruleKind: kind,
    datasetId: rule.dataset_id,
    entityFieldId: typeof ast.entity_field_id === "string" ? ast.entity_field_id : "",
    per,
    dateFieldId: typeof ast.date_field_id === "string" ? ast.date_field_id : "",
    mode: top.mode,
    items,
    matchLabel: text(out.match),
    otherLabel: text(out.else),
  };
}

/** "retailers" for a "Retailer" column; "rows in Tertiary Scans" when counting rows. */
export function countedNoun(form: RuleForm, dataset: Dataset | undefined): string {
  const entity = dataset?.fields.find((f) => f.id === form.entityFieldId);
  if (entity === undefined) return dataset === undefined ? "rows" : `rows in ${dataset.name}`;
  const word = entity.name.toLowerCase();
  return word.endsWith("s") ? word : `${word}s`;
}

/* ------------------------------------------------------------------ in plain words */

const OP_WORDS: Record<Op, string> = {
  eq: "is",
  ne: "is not",
  gt: "is more than",
  ge: "is at least",
  lt: "is less than",
  le: "is at most",
  between: "is between",
  in: "is one of",
  not_in: "is not one of",
  contains: "contains",
  is_empty: "is empty",
  before: "is before",
  after: "is after",
  in_last_days: "is in the last",
};

const AGG_WORDS: Record<Agg, string> = { count: "the number of", sum: "the total of", avg: "the average of" };

function shown(type: BuilderType, text: string): string {
  const v = text.trim();
  if (type === "number" || type === "date") return v;
  if (type === "boolean") return v === "true" ? "Yes" : "No";
  return `'${v}'`;
}

function conditionWords(cond: ConditionDraft, field: DatasetField | undefined, entity: DatasetField | undefined): string | null {
  if (field === undefined || cond.op === "" || conditionError(cond, field) !== null) return null;
  const type = valueType(cond, field) ?? "text";
  const subject = cond.agg === "" ? field.name : `${AGG_WORDS[cond.agg]} ${field.name} per ${entity?.name ?? "…"}`;
  const op = OP_WORDS[cond.op];
  switch (valueKind(cond.op)) {
    case "none":
      return `${subject} ${op}`;
    case "list":
      return `${subject} ${op} ${cond.values.map((v) => shown(type, v)).join(", ")}`;
    case "range":
      return `${subject} ${op} ${shown(type, cond.value)} and ${shown(type, cond.value2)}`;
    case "days":
      return `${subject} ${op} ${cond.value.trim()} days`;
    case "single":
      return `${subject} ${op} ${shown(type, cond.value)}`;
  }
}

/**
 * The rule as one sentence: "Leave out Sales Returns where Reason is 'DMG'." Only the
 * finished conditions are described; null until at least one is finished.
 */
export function describeRule(form: RuleForm, dataset: Dataset | undefined): string | null {
  if (dataset === undefined) return null;
  const fields = fieldsById(dataset);
  const entity = fields.get(form.entityFieldId);
  const words = (c: ConditionDraft) => conditionWords(c, fields.get(c.fieldId), entity);
  const parts = form.items.flatMap((item): string[] => {
    if (item.kind === "condition") {
      const w = words(item);
      return w === null ? [] : [w];
    }
    const inner = item.conditions.map(words).filter((w): w is string => w !== null);
    if (inner.length === 0) return [];
    return [inner.length === 1 ? (inner[0] ?? "") : `(${inner.join(item.mode === "all" ? " and " : " or ")})`];
  });
  if (parts.length === 0) return null;
  const where = parts.join(form.mode === "all" ? " and " : " or ");
  const period = form.per === "" ? "" : `, counted each ${form.per}`;
  if (form.ruleKind === "exclusion") return `Leave out ${dataset.name} where ${where}${period}.`;
  const match = form.matchLabel.trim() === "" ? "…" : form.matchLabel.trim();
  const other = form.otherLabel.trim();
  const rest = other === "" ? "" : `; the rest are "${other}"`;
  return `Call ${dataset.name} "${match}" where ${where}${period}${rest}.`;
}
