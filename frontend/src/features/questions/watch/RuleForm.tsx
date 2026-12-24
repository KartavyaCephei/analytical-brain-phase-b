/** New and edit of one watch rule (DSH-8). The limit is typed in the unit of the measure (DSH-9). */
import type { Schemas } from "../../../api/client";
import { useState } from "react";

type Rule = Schemas["WatchRule"];
type RuleBody = Schemas["WatchRuleBody"];
type RuleOptions = Schemas["WatchOptions"];

/** A rule that the user may still see. */
export type SeenRule = Rule & { area: string; measure: string; limit: number };

type Props = {
  rule?: SeenRule | undefined;
  options: RuleOptions;
  busy: boolean;
  save: (body: RuleBody) => void;
  remove: (rule: SeenRule) => void;
};

const keyOf = (m: { area: string; measure: string }) => m.area + "/" + m.measure;

export function RuleForm({ rule, options, busy, save, remove }: Props) {
  // "": the measure of the rule is no longer offered.
  const [key, setKey] = useState(() => {
    const first = rule ? options.measures.find((m) => keyOf(m) === keyOf(rule)) : options.measures[0];
    return first ? keyOf(first) : "";
  });
  const chosen = options.measures.find((m) => keyOf(m) === key);
  const area = options.areas.find((a) => a.area === chosen?.area);
  // A value belongs to one area.
  const [scope, setScope] = useState({ area: rule?.area ?? chosen?.area, value: rule?.scope_value ?? "" });
  const value = scope.area === chosen?.area ? scope.value : "";
  const [above, setAbove] = useState(rule?.above ?? false);
  const [limit, setLimit] = useState(rule ? String(rule.limit) : "");
  const [wrong, setWrong] = useState(false);
  // The stored value stays in the list when the server no longer offers it.
  const gone =
    rule?.scope_value && rule.area === chosen?.area && !area?.scopes.some((s) => s.value === rule.scope_value)
      ? rule.scope_value
      : null;
  return (
    <form
      noValidate
      className="flex flex-col gap-4"
      onSubmit={(e) => {
        e.preventDefault();
        if (!chosen) return;
        const number = Number(limit);
        if (limit.trim() === "" || !Number.isFinite(number)) {
          setWrong(true);
          return;
        }
        setWrong(false);
        save({
          area: chosen.area,
          measure: chosen.measure,
          scope_value: value || null,
          above,
          limit: number,
          enabled: rule?.enabled ?? true,
        });
      }}
    >
      <select
        aria-label="Measure"
        value={key}
        onChange={(e) => {
          const next = options.measures.find((m) => keyOf(m) === e.target.value);
          setKey(e.target.value);
          if (next && next.area !== scope.area) setScope({ area: next.area, value: "" });
          // The old limit is in the unit of the old measure.
          if (rule) setLimit("");
        }}
      >
        {!chosen && <option value="">Choose a measure</option>}
        {options.measures.map((m) => (
          <option key={keyOf(m)} value={keyOf(m)}>
            {m.label}
          </option>
        ))}
      </select>
      {(area?.scope_label ?? gone) && (
        <select
          aria-label={area?.scope_label ?? "Value"}
          value={value}
          onChange={(e) => {
            setScope({ area: chosen?.area, value: e.target.value });
          }}
        >
          <option value="">All</option>
          {gone && <option value={gone}>{rule?.scope_label ?? "Not available"}</option>}
          {area?.scopes.map((s) => (
            <option key={s.value} value={s.value}>
              {s.label}
            </option>
          ))}
        </select>
      )}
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
          aria-invalid={wrong}
          className="field mt-2"
          value={limit}
          onChange={(e) => {
            setLimit(e.target.value);
          }}
        />
      </label>
      {wrong && (
        <p role="alert" className="sub">
          Type a number for the threshold.
        </p>
      )}
      <div className="split">
        <button type="submit" className="primary" disabled={busy || !chosen}>
          Save rule
        </button>
        {rule && (
          <button
            type="button"
            className="link"
            disabled={busy}
            onClick={() => {
              remove(rule);
            }}
          >
            Delete rule
          </button>
        )}
      </div>
    </form>
  );
}
