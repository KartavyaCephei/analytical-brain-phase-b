import { keepPreviousData, useMutation, useQuery } from "@tanstack/react-query";
import { ChevronDown, ChevronUp, Plus, Trash2 } from "lucide-react";
import { useId, useRef, useState, type ReactNode } from "react";
import { previewRule, saveRule, useModelDatasets } from "../../../../api/builders";
import { ApiError, type Schemas } from "../../../../api/client";
import { useModelMetrics, useModelRules } from "../../../../api/model";
import { Alert } from "../../../../components/Alert";
import { Button } from "../../../../components/Button";
import { FormField } from "../../../../components/FormField";
import { Select } from "../../../../components/Select";
import { Skeleton } from "../../../../components/Skeleton";
import { Spinner } from "../../../../components/Spinner";
import { TextInput } from "../../../../components/TextInput";
import { formatPct, metricName } from "../format";
import { useModel } from "../modelContext";
import { Technical } from "../TabStates";
import { BuilderPanel } from "./BuilderPanel";
import { ConditionRow } from "./ConditionRow";
import {
  canPreview,
  countedNoun,
  describeRule,
  emptyCondition,
  emptyGroup,
  fromRule,
  hasCalculations,
  isValid,
  newRuleForm,
  output,
  RULE_KINDS,
  timeScope,
  toAst,
  validate,
  type ConditionDraft,
  type Dataset,
  type GroupDraft,
  type Mode,
  type Per,
  type RuleForm,
} from "./ruleModel";
import { useDebouncedValue } from "./useDebouncedValue";

export interface RuleBuilderProps {
  /** Edit an existing rule; omitted for "+ Create a rule". */
  ruleId?: string;
  onClose: () => void;
  onSaved: (rule: Schemas["ModelRule"]) => void;
}

const PANEL_WIDTH = "md:w-[min(880px,100vw)]";
/** The preview waits for a short pause in typing, then answers within a second (spec). */
const PREVIEW_DELAY_MS = 300;

const MODE_OPTIONS = [
  { value: "all", label: "all of these" },
  { value: "any", label: "any one of these" },
];

/** Open "Advanced" straight away when a saved rule already uses its choices. */
function usesAdvanced(form: RuleForm): boolean {
  return (
    form.per !== "" ||
    form.mode === "any" ||
    form.items.some((i) => i.kind === "group") ||
    (form.entityFieldId !== "" && !hasCalculations(form))
  );
}

const PER_OPTIONS = [
  { value: "", label: "No period" },
  { value: "month", label: "Month" },
  { value: "quarter", label: "Quarter" },
  { value: "year", label: "Year" },
];

/** Spec "Rule builder": a large side panel that produces a C5 rule; it never shows SQL. */
export function RuleBuilder({ ruleId, onClose, onSaved }: RuleBuilderProps) {
  const datasets = useModelDatasets();
  const rules = useModelRules();
  const title = ruleId === undefined ? "Create a business rule" : "Edit business rule";

  const shell = (body: ReactNode) => (
    <BuilderPanel
      title={title}
      dirty={false}
      onClose={onClose}
      widthClass={PANEL_WIDTH}
      footer={(close) => (
        <Button variant="secondary" onClick={close}>
          Cancel
        </Button>
      )}
    >
      <div className="px-6 py-5">{body}</div>
    </BuilderPanel>
  );

  if (datasets.isError || (ruleId !== undefined && rules.isError)) {
    return shell(
      <Alert
        tone="err"
        role="alert"
        title="We couldn't load your tables and columns."
        actions={
          <Button
            variant="secondary"
            onClick={() => {
              void datasets.refetch();
              void rules.refetch();
            }}
          >
            Try again
          </Button>
        }
      >
        <p>Check your connection, then try again.</p>
      </Alert>,
    );
  }
  if (datasets.data === undefined || (ruleId !== undefined && rules.data === undefined)) {
    return shell(
      <div aria-busy="true" aria-label="Loading the rule" className="flex flex-col gap-4">
        <Skeleton className="h-10 w-full" />
        <Skeleton className="h-24 w-full" />
        <Skeleton className="h-10 w-2/3" />
        <Skeleton className="h-28 w-full" />
      </div>,
    );
  }
  const tables = datasets.data;
  if (tables.length === 0) {
    return shell(<Alert tone="info" title="No tables are selected yet, so there is nothing to build a rule on." />);
  }

  let initial: RuleForm | null;
  if (ruleId === undefined) {
    initial = newRuleForm(tables[0]?.id ?? "");
  } else {
    const rule = rules.data?.find((r) => r.id === ruleId);
    initial = rule === undefined ? null : fromRule(rule);
    if (initial !== null && !tables.some((t) => t.id === initial?.datasetId)) initial = null;
  }
  if (initial === null) {
    return shell(
      <Alert tone="warn" role="alert" title="This rule can't be changed here.">
        <p>It may have been removed, or its table is no longer selected. Close this panel and check the list of rules.</p>
      </Alert>,
    );
  }

  return (
    <RuleEditor
      key={ruleId ?? "new"}
      title={title}
      ruleId={ruleId ?? null}
      initial={initial}
      tables={tables}
      onClose={onClose}
      onSaved={onSaved}
    />
  );
}

type EditorProps = {
  title: string;
  ruleId: string | null;
  initial: RuleForm;
  tables: readonly Dataset[];
  onClose: () => void;
  onSaved: (rule: Schemas["ModelRule"]) => void;
};

type SaveProblem = { name: string | null; general: { title: string; message: string } | null };

function RuleEditor({ title, ruleId, initial, tables, onClose, onSaved }: EditorProps) {
  const { showTechnical } = useModel();
  const [form, setForm] = useState<RuleForm>(initial);
  const [initialJson] = useState(() => JSON.stringify(initial));
  const [showErrors, setShowErrors] = useState(false);
  const [advanced, setAdvanced] = useState(() => usesAdvanced(initial));
  const [problem, setProblem] = useState<SaveProblem>({ name: null, general: null });
  const nameBox = useRef<HTMLDivElement>(null);
  const ids = useId();
  const focusName = () => {
    nameBox.current?.querySelector("input")?.focus();
  };

  const dataset = tables.find((t) => t.id === form.datasetId);
  const fields = dataset?.fields ?? [];
  const dateFields = fields.filter((f) => f.builder_type === "date");
  const errors = validate(form, dataset);
  const dirty = JSON.stringify(form) !== initialJson;

  const update = (patch: Partial<RuleForm>) => {
    setForm((current) => ({ ...current, ...patch }));
    setProblem((p) => ({ name: "name" in patch ? null : p.name, general: null }));
  };

  /* ---------------------------------------------------------------- live preview */
  const previewBody: Schemas["RulePreviewRequest"] | null =
    dataset !== undefined && canPreview(errors)
      ? { rule_type: form.ruleKind, dataset_id: dataset.id, time_scope: timeScope(form), condition: toAst(form, dataset) }
      : null;
  const previewKey = previewBody === null ? null : JSON.stringify(previewBody);
  const settledKey = useDebouncedValue(previewKey, PREVIEW_DELAY_MS);
  const preview = useQuery({
    queryKey: ["rule-preview", settledKey] as const,
    queryFn: () => previewRule(JSON.parse(settledKey ?? "{}") as Schemas["RulePreviewRequest"]),
    enabled: settledKey !== null && settledKey === previewKey,
    placeholderData: keepPreviousData,
    staleTime: 60_000,
    retry: false,
  });

  /* ---------------------------------------------------------------- save */
  const save = useMutation({
    mutationFn: (body: Schemas["RuleDraft"]) => saveRule(ruleId, body),
    onSuccess: (rule) => {
      onSaved(rule);
    },
    onError: (error) => {
      if (error instanceof ApiError && error.status === 409) {
        setProblem({ name: "A rule with this name already exists. Choose another name.", general: null });
        focusName();
      } else if (error instanceof ApiError && error.status === 422) {
        setProblem({ name: null, general: { title: "We couldn't save this rule.", message: error.message } });
      } else if (error instanceof ApiError && error.status === 403) {
        setProblem({
          name: null,
          general: { title: "We couldn't save this rule.", message: "Your role can view business logic but not change it. Ask an admin or a business reviewer." },
        });
      } else if (error instanceof ApiError && error.status === 404) {
        setProblem({
          name: null,
          general: { title: "We couldn't save this rule.", message: "This rule no longer exists. Close this panel and check the list." },
        });
      } else {
        const message =
          error instanceof ApiError && error.isNetwork
            ? "We couldn't reach the server. Check your connection and try again."
            : "Something went wrong on our side. Try again in a moment.";
        setProblem({ name: null, general: { title: "We couldn't save this rule.", message } });
      }
    },
  });

  const onSave = () => {
    setShowErrors(true);
    if (!isValid(errors) || dataset === undefined) {
      if (errors.name !== null) focusName();
      return;
    }
    const description = form.description.trim();
    save.mutate({
      name: form.name.trim(),
      description: description === "" ? null : description,
      rule_type: form.ruleKind,
      dataset_id: dataset.id,
      time_scope: timeScope(form),
      output: output(form),
      condition: toAst(form, dataset),
    });
  };

  /* ---------------------------------------------------------------- form changes */
  const setItem = (key: string, next: ConditionDraft | GroupDraft) => {
    update({ items: form.items.map((i) => (i.key === key ? next : i)) });
  };
  const removeItem = (key: string) => {
    update({ items: form.items.filter((i) => i.key !== key) });
  };
  const setTable = (datasetId: string) => {
    update({ datasetId, entityFieldId: "", dateFieldId: "", items: [emptyCondition()] });
  };
  const setEntity = (entityFieldId: string) => {
    update({ entityFieldId });
  };
  const setPer = (per: Per | "") => {
    const dateFieldId = per === "" ? "" : form.dateFieldId !== "" ? form.dateFieldId : (dateFields[0]?.id ?? "");
    update({ per, dateFieldId });
  };

  const rowError = (key: string) => (showErrors ? (errors.rows.get(key) ?? null) : null);
  const calculations = hasCalculations(form);
  const sentence = describeRule(form, dataset);
  /** "Condition 2", "Group 1": each item's number among items of its kind. */
  const numbers = form.items.map((item, i) => form.items.slice(0, i + 1).filter((x) => x.kind === item.kind).length);

  /** "For each": what a number of / total of / average of is worked out for. */
  const entitySelect = (label: string) => (
    <FormField label={label}>
      {(control) => (
        <Select
          control={control}
          aria-label="For each"
          options={[
            { value: "", label: calculations ? "Choose…" : "Each record" },
            ...fields.filter((f) => f.builder_type !== "date").map((f) => ({ value: f.id, label: f.name })),
          ]}
          value={form.entityFieldId}
          onChange={(e) => {
            setEntity(e.target.value);
          }}
        />
      )}
    </FormField>
  );

  const footer = (requestClose: () => void) => (
    <>
      <Button variant="secondary" onClick={requestClose}>
        Cancel
      </Button>
      <Button onClick={onSave} loading={save.isPending} loadingLabel="Saving…">
        Save rule
      </Button>
    </>
  );

  return (
    <BuilderPanel signal={preview.dataUpdatedAt} title={title} dirty={dirty} onClose={onClose} widthClass={PANEL_WIDTH} footer={footer}>
      <div className="flex h-full min-h-0 flex-col">
        <div className="min-h-0 flex-1 overflow-y-auto px-6 py-5">
          <div className="flex flex-col gap-6">
            <div ref={nameBox} className="grid gap-4 md:grid-cols-2">
              <FormField label="Rule name" required error={problem.name ?? (showErrors ? errors.name : null)}>
                {(control) => (
                  <TextInput
                    control={control}
                    value={form.name}
                    placeholder="e.g. Active customer"
                    maxLength={200}
                    onChange={(e) => {
                      update({ name: e.target.value });
                    }}
                  />
                )}
              </FormField>
              <FormField label="Description">
                {(control) => (
                  <TextInput
                    control={control}
                    value={form.description}
                    placeholder="What it means, in a sentence"
                    onChange={(e) => {
                      update({ description: e.target.value });
                    }}
                  />
                )}
              </FormField>
            </div>

            <fieldset className="flex flex-col gap-2">
              <legend id={`${ids}-kind`} className="mb-2 text-sm font-medium text-text-2">
                What does this rule do?
              </legend>
              <div role="radiogroup" aria-labelledby={`${ids}-kind`} className="grid gap-2 md:grid-cols-3">
                {RULE_KINDS.map((k) => (
                  <label
                    key={k.kind}
                    className={`flex cursor-pointer items-start gap-2.5 rounded-card border p-3 text-sm transition-colors duration-150 ${form.ruleKind === k.kind ? "border-brand bg-brand-soft" : "border-border hover:bg-hover"}`}
                  >
                    <input
                      type="radio"
                      name="rule-kind"
                      className="mt-0.5 accent-brand"
                      checked={form.ruleKind === k.kind}
                      onChange={() => {
                        update({ ruleKind: k.kind });
                      }}
                    />
                    <span className="flex flex-col">
                      <span className="font-medium text-text">{k.label}</span>
                      <span className="text-xs text-muted">{k.example}</span>
                    </span>
                  </label>
                ))}
              </div>
            </fieldset>

            <div className="grid gap-4 sm:grid-cols-2">
              <FormField label="Table">
                {(control) => (
                  <div className="flex flex-col gap-1">
                    <Select
                      control={control}
                      options={tables.map((t) => ({ value: t.id, label: t.name }))}
                      value={form.datasetId}
                      onChange={(e) => {
                        setTable(e.target.value);
                      }}
                    />
                    {showTechnical && dataset?.technical_name != null && <Technical>{dataset.technical_name}</Technical>}
                  </div>
                )}
              </FormField>
              {calculations && entitySelect("Count, total or average it for each")}
            </div>

            <section aria-label="Conditions" className="flex flex-col gap-3">
              <h3 className="text-sm font-medium text-text-2">Which records does it apply to?</h3>
              {(form.items.length > 1 || form.mode === "any") && (
                <div className="flex flex-wrap items-center gap-2 text-sm text-text-2">
                  Records must match
                  <span className="w-44">
                    <Select
                      control={{ id: `${ids}-mode`, describedBy: undefined, invalid: false }}
                      aria-label="Which conditions must be true"
                      options={MODE_OPTIONS}
                      value={form.mode}
                      onChange={(e) => {
                        update({ mode: e.target.value as Mode });
                      }}
                    />
                  </span>
                </div>
              )}

              {form.items.map((item, index) => {
                const no = numbers[index] ?? index + 1;
                if (item.kind === "condition") {
                  const n = no;
                  return (
                    <ConditionRow
                      key={item.key}
                      label={`Condition ${String(n)}`}
                      removeLabel={`Remove condition ${String(n)}`}
                      cond={item}
                      fields={fields}
                      allowCalculations
                      error={rowError(item.key)}
                      onChange={(next) => {
                        setItem(item.key, next);
                      }}
                      onRemove={() => {
                        removeItem(item.key);
                      }}
                    />
                  );
                }
                const g = no;
                return (
                  <div
                    key={item.key}
                    role="group"
                    aria-label={`Group ${String(g)}`}
                    className="flex flex-col gap-3 rounded-card border border-dashed border-border-strong bg-subtle p-3"
                  >
                    <div className="flex items-center justify-between gap-2">
                      <p className="flex items-center gap-2 text-sm font-medium text-text-2">
                        <span className="w-24">
                          <Select
                            control={{ id: `${item.key}-mode`, describedBy: undefined, invalid: false }}
                            aria-label={`Which conditions in group ${String(g)} must be true`}
                            options={MODE_OPTIONS}
                            value={item.mode}
                            onChange={(e) => {
                              setItem(item.key, { ...item, mode: e.target.value as Mode });
                            }}
                          />
                        </span>
                        of these are true:
                      </p>
                      <Button
                        variant="ghost"
                        icon={Trash2}
                        onClick={() => {
                          removeItem(item.key);
                        }}
                      >
                        Remove group {g}
                      </Button>
                    </div>
                    {item.conditions.map((cond, i) => (
                      <ConditionRow
                        key={cond.key}
                        label={`Condition ${String(i + 1)} in group ${String(g)}`}
                        removeLabel={`Remove condition ${String(i + 1)} in group ${String(g)}`}
                        cond={cond}
                        fields={fields}
                        allowCalculations={false}
                        error={rowError(cond.key)}
                        onChange={(next) => {
                          setItem(item.key, { ...item, conditions: item.conditions.map((c) => (c.key === cond.key ? next : c)) });
                        }}
                        onRemove={() => {
                          const rest = item.conditions.filter((c) => c.key !== cond.key);
                          if (rest.length === 0) removeItem(item.key);
                          else setItem(item.key, { ...item, conditions: rest });
                        }}
                      />
                    ))}
                    <div>
                      <Button
                        variant="ghost"
                        icon={Plus}
                        onClick={() => {
                          setItem(item.key, { ...item, conditions: [...item.conditions, emptyCondition()] });
                        }}
                      >
                        Add condition to group {g}
                      </Button>
                    </div>
                  </div>
                );
              })}

              <div className="flex flex-wrap gap-2">
                <Button
                  variant="ghost"
                  icon={Plus}
                  onClick={() => {
                    update({ items: [...form.items, emptyCondition()] });
                  }}
                >
                  Add condition
                </Button>
                {advanced && (
                  <Button
                    variant="ghost"
                    icon={Plus}
                    onClick={() => {
                      update({ items: [...form.items, emptyGroup(form.mode === "all" ? "any" : "all")] });
                    }}
                  >
                    Add group ({form.mode === "all" ? "any one" : "all"} of…)
                  </Button>
                )}
              </div>
              {showErrors && errors.conditions !== null && <p className="text-sm text-err">{errors.conditions}</p>}
              {errors.setup !== null && (showErrors || errors.rows.size === 0) && (
                <p className="text-sm text-err">{errors.setup}</p>
              )}
            </section>

            <section aria-label="Advanced choices" className="flex flex-col gap-3">
              <Button
                variant="ghost"
                iconAfter={advanced ? ChevronUp : ChevronDown}
                className="h-8 self-start px-2.5"
                aria-expanded={advanced}
                onClick={() => {
                  setAdvanced((open) => !open);
                }}
              >
                Advanced
              </Button>
              {advanced && (
                <div className="grid gap-4 sm:grid-cols-3">
                  {!calculations && entitySelect("For each")}
                  <FormField label="Per">
                    {(control) => (
                      <Select
                        control={control}
                        options={PER_OPTIONS}
                        value={form.per}
                        disabled={dateFields.length === 0}
                        onChange={(e) => {
                          setPer(e.target.value as Per | "");
                        }}
                      />
                    )}
                  </FormField>
                  {form.per !== "" && (
                    <FormField label="Date column">
                      {(control) => (
                        <Select
                          control={control}
                          placeholder="Choose…"
                          options={dateFields.map((f) => ({ value: f.id, label: f.name }))}
                          value={form.dateFieldId}
                          onChange={(e) => {
                            update({ dateFieldId: e.target.value });
                          }}
                        />
                      )}
                    </FormField>
                  )}
                </div>
              )}
            </section>

            {form.ruleKind !== "exclusion" && (
              <section aria-labelledby={`${ids}-result`} className="flex flex-col gap-3">
                <h3 id={`${ids}-result`} className="text-sm font-medium text-text-2">
                  Result
                </h3>
                <div className="grid gap-4 sm:grid-cols-2">
                  <FormField
                    label="Matching records are"
                    required
                    error={showErrors ? errors.matchLabel : null}
                  >
                    {(control) => (
                      <TextInput
                        control={control}
                        placeholder="e.g. Active"
                        value={form.matchLabel}
                        onChange={(e) => {
                          update({ matchLabel: e.target.value });
                        }}
                      />
                    )}
                  </FormField>
                  <FormField label="Others are">
                    {(control) => (
                      <TextInput
                        control={control}
                        placeholder="e.g. Inactive"
                        value={form.otherLabel}
                        onChange={(e) => {
                          update({ otherLabel: e.target.value });
                        }}
                      />
                    )}
                  </FormField>
                </div>
              </section>
            )}
          </div>
        </div>

        <div className="flex flex-col gap-3 border-t border-border bg-subtle px-6 py-4">
          {showErrors && !isValid(errors) && (
            <p className="text-sm text-err">Some details are missing or not right. Check the highlighted fields.</p>
          )}
          {problem.general !== null && (
            <Alert tone="err" role="alert" title={problem.general.title}>
              <p>{problem.general.message}</p>
            </Alert>
          )}
          <section role="region" aria-label="This rule in plain words" className="flex flex-col gap-1">
            <h3 className="eyebrow">In plain words</h3>
            <p className={`text-sm ${sentence === null ? "text-muted" : "font-medium text-text"}`}>
              {sentence ?? "Pick a column to see the rule in plain words."}
            </p>
          </section>
          <RulePreviewBox
            form={form}
            dataset={dataset}
            ready={previewBody !== null}
            updating={previewKey !== settledKey || preview.isFetching}
            result={preview.data}
            failure={preview.isError && !preview.isFetching ? preview.error : null}
            onRetry={() => {
              void preview.refetch();
            }}
          />
        </div>
      </div>
    </BuilderPanel>
  );
}

type PreviewProps = {
  form: RuleForm;
  dataset: Dataset | undefined;
  ready: boolean;
  updating: boolean;
  result: Schemas["RulePreview"] | undefined;
  failure: Error | null;
  onRetry: () => void;
};

/** Spec: count, % and the metrics affected; updates within a second; never SQL. */
function RulePreviewBox({ form, dataset, ready, updating, result, failure, onRetry }: PreviewProps) {
  const metrics = useModelMetrics();
  const number = (n: number) => new Intl.NumberFormat().format(n);
  const noun = countedNoun(form, dataset);

  let body: ReactNode;
  if (!ready) {
    body = <p className="text-sm text-muted">Finish the conditions to see how many records match.</p>;
  } else if (failure !== null) {
    body = (
      <div className="flex flex-wrap items-center gap-3">
        <p className="text-sm text-text-2">
          {failure instanceof ApiError && failure.status === 422
            ? failure.message
            : failure instanceof ApiError && failure.code === "preview_timeout"
              ? "Counting took too long on your database. Try again, or narrow the rule."
              : "We couldn't count the matching records right now."}
        </p>
        <Button variant="secondary" onClick={onRetry}>
          Try again
        </Button>
      </div>
    );
  } else if (result === undefined) {
    body = (
      <div className="flex flex-col gap-2" aria-hidden="true">
        <Skeleton className="h-5 w-2/3" />
        <Skeleton className="h-4 w-1/2" />
      </div>
    );
  } else {
    const pct = formatPct(result.pct);
    const label = form.matchLabel.trim() === "" ? "in the group" : form.matchLabel.trim();
    const main =
      form.ruleKind === "exclusion"
        ? `Excludes ${number(result.matching)} of ${number(result.total)} ${noun} (${pct})`
        : `${number(result.matching)} of ${number(result.total)} ${noun} are ${label} (${pct})`;
    const names = result.affected_metric_ids
      .map((id) => metrics.data?.find((m) => m.id === id))
      .filter((m) => m !== undefined)
      .map(metricName);
    body = (
      <div className={`flex flex-col gap-2 transition-opacity duration-150 ${updating ? "opacity-60" : ""}`}>
        <p className="text-base font-semibold text-text tabular-nums">{main}</p>
        <div aria-hidden="true" className="h-2 w-full max-w-md overflow-hidden rounded-full bg-hover">
          <div className="h-full rounded-full bg-brand" style={{ width: `${String(Math.min(100, Math.max(0, result.pct)))}%` }} />
        </div>
        {form.ruleKind !== "exclusion" && form.otherLabel.trim() !== "" && (
          <p className="text-sm text-text-2 tabular-nums">
            {number(result.total - result.matching)} are {form.otherLabel.trim()}
          </p>
        )}
        {form.per !== "" && <p className="text-xs text-muted">Counted per {form.per}, in the latest complete {form.per}.</p>}
        {names.length > 0 && <p className="text-sm text-text-2">Affects: {names.join(", ")}</p>}
      </div>
    );
  }

  return (
    <section role="region" aria-label="Preview" className="flex flex-col gap-2">
      <div className="flex items-center justify-between gap-3">
        <h3 className="eyebrow">Preview</h3>
        <p aria-live="polite" className="flex items-center gap-1.5 text-xs text-muted">
          {ready && updating && (
            <>
              <Spinner />
              Updating…
            </>
          )}
        </p>
      </div>
      {body}
    </section>
  );
}
