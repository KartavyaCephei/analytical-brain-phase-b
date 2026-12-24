/** The watchlist of Home (step 16). The server says value, state, difference and the two bar positions (DSH-11). */
import type { Schemas } from "../../../api/client";
import { useRef, useState } from "react";
import { Plus } from "lucide-react";
import { errorText } from "../../../api/errors";
import { Alert } from "../../../components/Alert";
import { Dialog } from "../shell/Dialog";
import { RuleForm, type SeenRule } from "./RuleForm";

type Rule = Schemas["WatchRule"];
type RuleBody = Schemas["WatchRuleBody"];
type RuleCheck = Schemas["WatchResult"];
type RuleOptions = Schemas["WatchOptions"];
type WatchCheck = Schemas["WatchCheck"];

export type WatchProps = {
  rules: Rule[];
  options: RuleOptions;
  check?: WatchCheck;
  /** The check could not run: no row waits for it. */
  checkFailed?: boolean;
  /** A promise that fails keeps the form open and shows why. Without `ruleId`: a new rule. */
  save: (body: RuleBody, ruleId?: string) => unknown;
  remove: (ruleId: string) => unknown;
};

const STATES: Record<RuleCheck["state"], { name: string; colour: string }> = {
  within: { name: "Within limit", colour: "bg-ok" },
  triggered: { name: "Triggered", colour: "bg-err" },
  paused: { name: "Paused", colour: "bg-border-strong" },
  no_data: { name: "No data", colour: "bg-border-strong" },
  unavailable: { name: "Not available", colour: "bg-border-strong" },
};
const percent = (position: number) => String(100 * Math.min(1, Math.max(0, position))) + "%";
const seen = (rule: Rule): rule is SeenRule => rule.area !== null && rule.measure !== null && rule.limit !== null;

/** What is open: the form (without a rule: a new one) or the question before a delete. */
type Sheet = { rule?: SeenRule } | { doomed: string };

/** Without its data the place is empty (SEAM-F). */
export function HomeWatch({ rules, options, check, checkFailed = false, save, remove }: Partial<WatchProps>) {
  const [sheet, setSheet] = useState<Sheet | null>(null);
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState<string | null>(null);
  const sending = useRef(false);
  if (!rules || !options || !save || !remove) return null;

  const open = (next: Sheet | null) => {
    setFailure(null);
    setSheet(next);
  };
  const close = () => {
    open(null);
  };
  /** One change at a time. The sheet it came from closes when it is done. */
  const send = async (change: () => unknown) => {
    if (sending.current) return;
    sending.current = true;
    setBusy(true);
    setFailure(null);
    try {
      await change();
      setSheet((now) => (now === sheet ? null : now));
    } catch (error) {
      setFailure(errorText(error));
    } finally {
      sending.current = false;
      setBusy(false);
    }
  };
  const alert = failure && <Alert tone="err" role="alert" title={failure} />;
  const offered = options.measures.length > 0;
  const hidden = rules.filter((r) => !seen(r)).map((r) => r.rule_id);

  return (
    <div className="min-w-0">
      <div className="split">
        <h2>Watchlist</h2>
        <button
          type="button"
          className="primary"
          disabled={!offered}
          onClick={() => {
            open({});
          }}
        >
          <Plus size={16} aria-hidden="true" />
          New rule
        </button>
      </div>
      {!offered && <p className="sub mt-2">No measure is offered for a rule.</p>}
      {!sheet && alert}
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
        if (!seen(rule)) {
          const number = hidden.length > 1 ? " " + String(hidden.indexOf(rule.rule_id) + 1) : "";
          return (
            <div key={rule.rule_id} className="rule split gap-6 py-6">
              <h3>Not available</h3>
              <button
                type="button"
                className="link p-1"
                aria-label={"Delete unavailable rule" + number}
                disabled={busy}
                onClick={() => {
                  open({ doomed: rule.rule_id });
                }}
              >
                Delete
              </button>
            </div>
          );
        }
        const result = check?.rules.find((r) => r.rule_id === rule.rule_id);
        const state = !rule.enabled ? STATES.paused : result ? STATES[result.state] : null;
        const waiting = !check && !checkFailed;
        const name = [rule.measure_label, rule.scope_label].filter(Boolean).join(" · ");
        return (
          <div key={rule.rule_id} className="rule grid items-center gap-6 py-6 md:grid-cols-[1fr_1.3fr_auto]">
            <div className="min-w-0">
              <div className="row cap mb-2">
                {state && <span aria-hidden="true" className={"size-2 rounded-full " + state.colour} />}
                {state?.name ?? (waiting ? "Checking…" : "Not checked")}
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
                  open({ rule });
                }}
              >
                Edit
              </button>
              <button
                type="button"
                className="btn"
                aria-label={(rule.enabled ? "Pause " : "Resume ") + name}
                disabled={busy}
                onClick={() => {
                  const { area, measure, scope_value, above, limit, enabled } = rule;
                  void send(() => save({ area, measure, scope_value, above, limit, enabled: !enabled }, rule.rule_id));
                }}
              >
                {rule.enabled ? "Pause" : "Resume"}
              </button>
            </div>
          </div>
        );
      })}
      {sheet &&
        ("doomed" in sheet ? (
          <Dialog key="delete" title="Delete this rule?" close={close}>
            {alert}
            <div className="split mt-4">
              <button
                type="button"
                className="primary"
                disabled={busy}
                onClick={() => {
                  void send(() => remove(sheet.doomed));
                }}
              >
                Delete
              </button>
              <button type="button" className="link" data-start onClick={close}>
                Cancel
              </button>
            </div>
          </Dialog>
        ) : (
          <Dialog key="form" title="Watch a metric" close={close}>
            <RuleForm
              rule={sheet.rule}
              options={options}
              busy={busy}
              save={(body) => {
                void send(() => save(body, sheet.rule?.rule_id));
              }}
              remove={(rule) => {
                open({ doomed: rule.rule_id });
              }}
            />
            {alert}
          </Dialog>
        ))}
    </div>
  );
}
