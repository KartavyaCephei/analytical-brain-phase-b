/** Words and numbers for Screen 5, in the user's locale (spec section 3). */
import type { Schemas } from "../../../api/client";

type Rule = Schemas["ModelRule"];
type Metric = Schemas["ModelMetric"];

/** `locale` undefined = the browser's language (the company locale is not in the API yet). */
export function formatPct(value: number, locale?: string): string {
  return `${new Intl.NumberFormat(locale, { maximumFractionDigits: 1 }).format(value)}%`;
}

export function plural(n: number, word: string, many = `${word}s`): string {
  return `${new Intl.NumberFormat().format(n)} ${n === 1 ? word : many}`;
}

/** The metric's business name (the technical name is shown to the data team only). */
export function metricName(metric: Metric): string {
  return metric.display_name ?? metric.name;
}

/** Units written before the number (currency symbols); others go after it ("2,837 coils"). */
function unitBefore(unit: string): boolean {
  return unit.length <= 2 && !/[\p{L}%]/u.test(unit);
}

/** "₹1,106,625", "30.1%", "2,837 coils"; at most 3 significant decimals (spec section 3). */
export function formatValue(value: string | null, unit: string | null, locale?: string): string {
  if (value === null) return "—";
  const number = Number(value);
  if (!Number.isFinite(number)) return value;
  const text = new Intl.NumberFormat(locale, { maximumFractionDigits: Math.abs(number) >= 100 ? 0 : 1 }).format(number);
  if (unit === null || unit === "") return text;
  if (unit === "%") return `${text}%`;
  return unitBefore(unit) ? `${unit}${text}` : `${text} ${unit}`;
}

/** "Nov 2026". */
export function formatPeriod(period: string, locale?: string): string {
  return new Intl.DateTimeFormat(locale, { month: "short", year: "numeric", timeZone: "UTC" }).format(new Date(period));
}

/** The rule's live effect: "Excludes 3% of rows in Tertiary Scans" (null if not measured). */
export function ruleEffect(rule: Rule, datasetName: string | null): string | null {
  if (rule.effect_pct === null) return null;
  const where = datasetName === null ? "of rows" : `of rows in ${datasetName}`;
  const verb = rule.rule_type === "exclusion" ? "Excludes" : "Applies to";
  return `${verb} ${formatPct(rule.effect_pct)} ${where}`;
}

export function usedByText(count: number): string {
  return count === 0 ? "Not used yet" : plural(count, "metric");
}

export const DIRECTION_TEXT: Record<Schemas["Direction"], string> = {
  increase: "Higher is better",
  decrease: "Lower is better",
  neutral: "Neither higher nor lower is better",
};

/** "Can be added up across zones?" in words (spec Tab 2). */
export const ADDITIVITY_TEXT: Record<Schemas["Additivity"], string> = {
  additive: "Yes. It can be added up across zones, products and months.",
  semi_additive: "Partly. It can be added up across zones and products, but not across months.",
  non_additive:
    "No. It can't be added up across zones or months; we recalculate it for each total instead.",
};
