/** The watchlist of Home (step 16). The server says value, state, difference and the two bar positions (DSH-11). */
import { useState } from "react";
import { Plus } from "lucide-react";
import { Dialog } from "../shell/Dialog";
import { RuleForm, type Rule, type RuleBody, type RuleOptions } from "./RuleForm";

/** No server type yet, step 16: the reply of POST /watch-rules/check. Positions are fractions of the bar, 0 to 1. */
export type RuleCheck = {
  rule_id: string;
  state: "within" | "triggered" | "paused" | "no_data" | "unavailable";
  value_text?: string | null;
  difference_text?: string | null;
  value_position?: number | null;
  limit_position?: number | null;
  message?: string | null;
};
export type WatchProps = {
  rules: Rule[];
  options: RuleOptions;
  check?: { period_text: string; outside_count: number; rules: RuleCheck[] };
  save: (body: RuleBody) => void;
  remove: (ruleId: string) => void;
};

const STATES: Record<RuleCheck["state"], { name: string; colour: string }> = {
  within: { name: "Within limit", colour: "bg-ok" },
  triggered: { name: "Triggered", colour: "bg-err" },
  paused: { name: "Paused", colour: "bg-border-strong" },
  no_data: { name: "No data", colour: "bg-border-strong" },
  unavailable: { name: "Not available", colour: "bg-border-strong" },
};
const percent = (position: number) => String(100 * Math.min(1, Math.max(0, position))) + "%";

/** Without its data the place is empty (SEAM-F). */
export function HomeWatch({ rules, options, check, save, remove }: Partial<WatchProps>) {
  // null: closed. Without a rule: a new one.
  const [form, setForm] = useState<{ rule?: Rule } | null>(null);
  if (!rules || !options || !save || !remove) return null;
  const close = () => {
    setForm(null);
  };
  return (
    <div className="min-w-0">
      <div className="split">
        <h2>Watchlist</h2>
        <button
          type="button"
          className="primary"
          onClick={() => {
            setForm({});
          }}
        >
          <Plus size={16} aria-hidden="true" />
          New rule
        </button>
      </div>
      {check && (
        <div className="my-4 flex items-center gap-4 rounded-xl bg-subtle p-4">
          <span className="display text-3xl">{check.outside_count}</span>
          <div>
            <h3>{check.outside_count === 1 ? "Measure outside its limit" : "Measures outside their limits"}</h3>
            <p className="sub mt-1">{check.period_text} · No notifications are sent</p>
          </div>
        </div>
      )}
      {rules.length === 0 && <p className="sub py-4">No rules yet.</p>}
      {rules.map((rule) => {
        const result = check?.rules.find((r) => r.rule_id === rule.rule_id);
        const state = rule.enabled ? (result ? STATES[result.state] : null) : STATES.paused;
        const name = rule.measure_label + " · " + rule.scope_label;
        return (
          <div key={rule.rule_id} className="rule grid items-center gap-6 py-6 md:grid-cols-[1fr_1.3fr_auto]">
            <div className="min-w-0">
              <div className="row cap mb-2">
                {state && <span aria-hidden="true" className={"size-2 rounded-full " + state.colour} />}
                {state?.name ?? "Checking…"}
              </div>
              <h3 className="wrap-anywhere">{name}</h3>
              <div className="sub">
                {rule.above ? "Above " : "Below "}
                {rule.limit_text}
              </div>
            </div>
            <div className="min-w-0">
              <div className="split mb-3">
                <b>{result?.value_text}</b>
                {result?.difference_text && <span className="sub">{result.difference_text} vs limit</span>}
              </div>
              {result?.message && <p className="sub">{result.message}</p>}
              {result?.value_position != null && (
                <div aria-hidden="true" className="relative h-2 rounded bg-subtle">
                  <div
                    className={"h-full origin-left animate-qa-fill rounded " + (state?.colour ?? "bg-border-strong")}
                    style={{ width: percent(result.value_position) }}
                  />
                  {result.limit_position != null && (
                    <div className="absolute -top-1.5 h-5 w-0.5 bg-brand" style={{ left: percent(result.limit_position) }} />
                  )}
                </div>
              )}
            </div>
            <div className="row">
              <button
                type="button"
                className="link p-1"
                aria-label={"Edit " + name}
                onClick={() => {
                  setForm({ rule });
                }}
              >
                Edit
              </button>
              <button
                type="button"
                className="btn"
                aria-label={(rule.enabled ? "Pause " : "Resume ") + name}
                onClick={() => {
                  save({
                    rule_id: rule.rule_id,
                    area: rule.area,
                    measure: rule.measure,
                    scope_value: rule.scope_value ?? null,
                    above: rule.above,
                    limit: rule.limit,
                    enabled: !rule.enabled,
                  });
                }}
              >
                {rule.enabled ? "Pause" : "Resume"}
              </button>
            </div>
          </div>
        );
      })}
      {form && (
        <Dialog title="Watch a metric" close={close}>
          <RuleForm
            rule={form.rule}
            options={options}
            save={(body) => {
              save(body);
              close();
            }}
            remove={(id) => {
              remove(id);
              close();
            }}
          />
        </Dialog>
      )}
    </div>
  );
}
