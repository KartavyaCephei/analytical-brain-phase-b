import { useState } from "react";
import { ListSearch } from "../../../components/ListSearch";
import { matches } from "../../../components/matches";
import { Filter, Pencil, Plus } from "lucide-react";
import type { Schemas } from "../../../api/client";
import { Button } from "../../../components/Button";
import { ConfidenceBadge } from "../../../components/ConfidenceBadge";
import { EmptyState } from "../../../components/EmptyState";
import { StatusPill } from "../../../components/StatusPill";
import { ruleEffect, usedByText } from "./format";
import { ItemActions } from "./ItemActions";
import { useModel } from "./modelContext";
import { Technical } from "./TabStates";
import { useTabActions } from "./tabActions";

type Rule = Schemas["ModelRule"];

const TH = "border-b border-border bg-subtle px-4 py-2.5 text-left text-xs font-medium text-muted";
const TD = "border-b border-border px-4 py-3 align-top";

type RulesPanelProps = {
  rules: Rule[];
  datasetName: (id: string) => string | null;
  onCreate: () => void;
  onEdit: (rule: Rule) => void;
};

/** Spec Tab 3: each rule in words, its live effect and how many metrics use it. */
export function RulesPanel({ rules, datasetName, onCreate, onEdit }: RulesPanelProps) {
  const { showTechnical, canEditRules, cardFor, canActOn, stateOf } = useModel();
  const hasActions =
    canEditRules ||
    rules.some((r) => {
      const card = cardFor(r);
      return card !== undefined && canActOn(card);
    });
  const confirmAll = useTabActions();
  const [search, setSearch] = useState("");
  const found = rules.filter((r) => matches(search, r.name, r.description, datasetName(r.dataset_id)));
  const createButton = canEditRules && (
    <Button icon={Plus} onClick={onCreate}>
      Create a rule
    </Button>
  );

  if (rules.length === 0) {
    return (
      <div className="rounded-card border border-border bg-surface">
        <EmptyState
          icon={Filter}
          message={canEditRules ? "No business rules yet. Create the first one." : "No business rules yet."}
          action={createButton}
        />
      </div>
    );
  }

  return (
    <div className="flex flex-col gap-4">
      {(createButton !== false || confirmAll !== null) && (
        <div className="flex flex-wrap items-center gap-2">
          {confirmAll}
          {createButton}
        </div>
      )}
      <ListSearch label="Search business rules" value={search} onChange={setSearch} shown={found.length} total={rules.length} />
      <div className="overflow-x-auto rounded-card border border-border bg-surface">
        <table className="w-full min-w-[600px] border-separate border-spacing-0 wrap-normal max-xl:[&_th]:px-2 max-xl:[&_td]:px-2">
          <caption className="sr-only">Business rules</caption>
          <thead>
            <tr>
              <th scope="col" className={`${TH} w-[24%] rounded-tl-card`}>
                Rule
              </th>
              <th scope="col" className={`${TH} min-w-[128px]`}>
                Meaning
              </th>
              <th scope="col" className={`${TH} w-16 xl:w-24`}>
                Used by
              </th>
              <th scope="col" className={`${TH} w-32 xl:w-40`}>
                Status
              </th>
              {hasActions && (
                <th scope="col" className={`${TH} w-60 rounded-tr-card`}>
                  <span className="sr-only">Actions</span>
                </th>
              )}
            </tr>
          </thead>
          <tbody>
            {found.map((rule) => {
              const effect = ruleEffect(rule, datasetName(rule.dataset_id));
              return (
                <tr key={rule.id} className="hover:bg-subtle">
                  <td className={TD}>
                    <div className="flex flex-col gap-1">
                      <span className="text-sm font-medium text-text">{rule.name}</span>
                      {showTechnical && (
                        <Technical>{`${rule.rule_type}${rule.time_scope === null || rule.time_scope === "none" ? "" : ` · ${rule.time_scope}`}`}</Technical>
                      )}
                    </div>
                  </td>
                  <td className={TD}>
                    <p className="text-sm text-text-2">{rule.description}</p>
                    {effect !== null && <p className="mt-1 text-xs font-medium text-info tabular-nums">{effect}</p>}
                  </td>
                  <td className={`${TD} text-sm text-text-2 tabular-nums`}>{usedByText(rule.used_by_metrics)}</td>
                  <td className={TD}>
                    <div className="flex flex-col items-start gap-1.5">
                      <StatusPill status={stateOf(rule)} />
                      {rule.confidence !== null && <ConfidenceBadge confidence={rule.confidence} />}
                    </div>
                  </td>
                  {hasActions && (
                    <td className={TD}>
                      <div className="flex items-center justify-end gap-1">
                        <ItemActions item={rule} name={rule.name} look="row" />
                        {canEditRules && (
                          <Button
                            variant="ghost"
                            icon={Pencil}
                            className="h-8 px-2!"
                            aria-label={`Edit ${rule.name}`}
                            onClick={() => {
                              onEdit(rule);
                            }}
                          />
                        )}
                      </div>
                    </td>
                  )}
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </div>
  );
}
