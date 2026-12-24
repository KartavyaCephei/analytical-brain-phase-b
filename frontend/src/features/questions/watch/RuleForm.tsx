/** New and edit of one watch rule (DSH-8). The limit is typed in the unit of the measure (DSH-9). */
import { useState } from "react";

/** No server type yet, step 16: a rule and the options of GET /watch-rules. */
export type Rule = {
  rule_id: string;
  area: string;
  measure: string;
  measure_label: string;
  scope_value?: string | null;
  scope_label: string;
  above: boolean;
  limit: number;
  limit_text: string;
  unit_label: string;
  enabled: boolean;
};
export type RuleOptions = {
  measures: { area: string; measure: string; label: string; unit_label: string }[];
  scope_label: string;
  scopes: { value: string; label: string }[];
};
/** The body of POST and PUT /watch-rules; `rule_id` only for a rule that exists. */
export type RuleBody = {
  rule_id?: string;
  area: string;
  measure: string;
  scope_value: string | null;
  above: boolean;
  limit: number;
  enabled: boolean;
};

type Props = { rule?: Rule | undefined; options: RuleOptions; save: (body: RuleBody) => void; remove: (ruleId: string) => void };

export function RuleForm({ rule, options, save, remove }: Props) {
  const found = options.measures.findIndex((m) => m.area === rule?.area && m.measure === rule.measure);
  const [measure, setMeasure] = useState(rule ? found : 0) // -1: the measure of the rule is no longer offered;
  const [scope, setScope] = useState(rule?.scope_value ?? "");
  const [above, setAbove] = useState(rule?.above ?? false);
  const [limit, setLimit] = useState(rule ? String(rule.limit) : "");
  const chosen = options.measures[measure];
  return (
    <form
      className="flex flex-col gap-4"
      onSubmit={(e) => {
        e.preventDefault();
        if (!chosen) return;
        save({
          ...(rule ? { rule_id: rule.rule_id } : {}),
          area: chosen.area,
          measure: chosen.measure,
          scope_value: scope || null,
          above,
          limit: Number(limit),
          enabled: rule?.enabled ?? true,
        });
      }}
    >
      <select
        aria-label="Measure"
        value={measure}
        onChange={(e) => {
          setMeasure(Number(e.target.value));
        }}
      >
        {measure < 0 && <option value={-1}>Choose a measure</option>}
        {options.measures.map((m, i) => (
          <option key={m.area + "/" + m.measure} value={i}>
            {m.label}
          </option>
        ))}
      </select>
      <select
        aria-label={options.scope_label}
        value={scope}
        onChange={(e) => {
          setScope(e.target.value);
        }}
      >
        <option value="">All</option>
        {options.scopes.map((s) => (
          <option key={s.value} value={s.value}>
            {s.label}
          </option>
        ))}
      </select>
      <select
        aria-label="Direction"
        value={above ? "above" : "below"}
        onChange={(e) => {
          setAbove(e.target.value === "above");
        }}
      >
        <option value="above">Above</option>
        <option value="below">Below</option>
      </select>
      <label>
        Threshold {chosen?.unit_label && "(" + chosen.unit_label + ")"}
        <input
          type="number"
          step="any"
          required
          className="field mt-2"
          value={limit}
          onChange={(e) => {
            setLimit(e.target.value);
          }}
        />
      </label>
      <div className="split">
        <button type="submit" className="primary">
          Save rule
        </button>
        {rule && (
          <button
            type="button"
            className="link"
            onClick={() => {
              remove(rule.rule_id);
            }}
          >
            Delete rule
          </button>
        )}
      </div>
    </form>
  );
}
