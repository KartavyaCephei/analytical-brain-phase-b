import { keepPreviousData, useMutation, useQuery } from "@tanstack/react-query";
import { Info } from "lucide-react";
import { useId, useRef, useState, type ReactNode } from "react";
import { previewMetric, saveMetric, useModelDatasets } from "../../../../api/builders";
import { ApiError, type Schemas } from "../../../../api/client";
import { useModelMetrics, useModelRules } from "../../../../api/model";
import { Alert } from "../../../../components/Alert";
import { Button } from "../../../../components/Button";
import { Combobox } from "../../../../components/Combobox";
import { FormField } from "../../../../components/FormField";
import { Select } from "../../../../components/Select";
import { Skeleton } from "../../../../components/Skeleton";
import { Spinner } from "../../../../components/Spinner";
import { TextInput } from "../../../../components/TextInput";
import { Tooltip } from "../../../../components/Tooltip";
import { formatPeriod, formatValue } from "../format";
import { useModel } from "../modelContext";
import { BuilderPanel } from "../rule-builder/BuilderPanel";
import { useDebouncedValue } from "../rule-builder/useDebouncedValue";
import { Technical } from "../TabStates";
import { TrendChart } from "../TrendChart";
import {
  canPreviewMetric,
  DIRECTIONS,
  FORMATS,
  fromMetric,
  HOW,
  howReason,
  metricValid,
  newMetricForm,
  NON_ADDITIVE_TOTAL,
  partsFrom,
  ruleReason,
  toDefinition,
  validateMetric,
  type MetricAgg,
  type MetricForm,
  type NumberFormat,
  type Part,
} from "./metricModel";

export interface MetricBuilderProps {
  /** Edit an existing metric; omitted for "+ Create a metric". */
  metricId?: string;
  onClose: () => void;
  onSaved: (metric: Schemas["ModelMetric"]) => void;
}

type Dataset = Schemas["ModelDataset"];

const PANEL_WIDTH = "md:w-[min(1120px,100vw)]";
/** The preview waits for a short pause, then answers within 2 seconds (spec). */
const PREVIEW_DELAY_MS = 400;

/** Spec "Metric builder": six short steps on the left, the live result on the right. */
export function MetricBuilder({ metricId, onClose, onSaved }: MetricBuilderProps) {
  const datasets = useModelDatasets();
  const metrics = useModelMetrics();
  const rules = useModelRules();
  const title = metricId === undefined ? "Create a metric" : "Edit metric";

  const shell = (body: ReactNode) => (
    <BuilderPanel
      metric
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

  if (datasets.isError || metrics.isError || rules.isError) {
    return shell(
      <Alert
        tone="err"
        role="alert"
        title="We couldn't load your tables, metrics and rules."
        actions={
          <Button
            variant="secondary"
            onClick={() => {
              void datasets.refetch();
              void metrics.refetch();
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
  if (datasets.data === undefined || metrics.data === undefined || rules.data === undefined) {
    return shell(
      <div aria-busy="true" aria-label="Loading the metric" className="grid gap-6 md:grid-cols-[1fr_320px]">
        <div className="flex flex-col gap-4">
          <Skeleton className="h-10 w-full" />
          <Skeleton className="h-32 w-full" />
          <Skeleton className="h-10 w-2/3" />
          <Skeleton className="h-10 w-1/2" />
        </div>
        <Skeleton className="h-64 w-full" />
      </div>,
    );
  }

  const parts = partsFrom(metrics.data, metricId ?? null);
  let initial: { form: MetricForm; extraParts: Part[] } | null = { form: newMetricForm(), extraParts: [] };
  if (metricId !== undefined) {
    const metric = metrics.data.find((m) => m.id === metricId);
    initial = metric === undefined ? null : fromMetric(metric, parts);
  }
  if (initial === null) {
    return shell(
      <Alert tone="warn" role="alert" title="This metric can't be changed here.">
        <p>It may have been removed, or it is calculated in a way the builder doesn't support. Close this panel and check the list of metrics.</p>
      </Alert>,
    );
  }

  return (
    <MetricEditor
      key={metricId ?? "new"}
      title={title}
      metricId={metricId ?? null}
      initial={initial.form}
      parts={[...parts, ...initial.extraParts]}
      tables={datasets.data}
      rules={rules.data}
      units={[...new Set(metrics.data.map((m) => m.unit).filter((u): u is string => u !== null && u !== ""))]}
      onClose={onClose}
      onSaved={onSaved}
    />
  );
}

type EditorProps = {
  title: string;
  metricId: string | null;
  initial: MetricForm;
  parts: readonly Part[];
  tables: readonly Dataset[];
  rules: readonly Schemas["ModelRule"][];
  units: readonly string[];
  onClose: () => void;
  onSaved: (metric: Schemas["ModelMetric"]) => void;
};

type SaveProblem = { name: string | null; general: { title: string; message: string } | null };

function Step({ n, title, children }: { n: number; title: string; children: ReactNode }) {
  return (
    <li className="flex flex-col gap-3 border-b border-border pb-6 last:border-b-0 last:pb-0">
      <h3 className="text-base font-semibold text-text">{`${String(n)}. ${title}`}</h3>
      {children}
    </li>
  );
}

function MetricEditor({ title, metricId, initial, parts, tables, rules, units, onClose, onSaved }: EditorProps) {
  const { showTechnical } = useModel();
  const ids = useId();
  const [form, setForm] = useState<MetricForm>(initial);
  const [initialJson] = useState(() => JSON.stringify(initial));
  const [showErrors, setShowErrors] = useState(false);
  const [problem, setProblem] = useState<SaveProblem>({ name: null, general: null });
  const nameBox = useRef<HTMLDivElement>(null);

  const dataset = tables.find((t) => t.id === form.datasetId);
  const fields = dataset?.fields ?? [];
  const field = fields.find((f) => f.id === form.fieldId);
  const dateFields = fields.filter((f) => f.builder_type === "date");
  const tableRules = rules.filter((r) => r.dataset_id === form.datasetId);
  const errors = validateMetric(form, fields);
  const dirty = JSON.stringify(form) !== initialJson;
  const shown = (e: string | null) => (showErrors ? e : null);

  const update = (patch: Partial<MetricForm>) => {
    setForm((current) => ({ ...current, ...patch }));
    setProblem((p) => ({ name: "name" in patch ? null : p.name, general: null }));
  };

  const setTable = (datasetId: string) => {
    const next = tables.find((t) => t.id === datasetId);
    const firstDate = next?.fields.find((f) => f.builder_type === "date")?.id ?? "";
    update({ datasetId, fieldId: "", agg: "", ruleIds: [], dateFieldId: firstDate });
  };
  const setColumn = (fieldId: string) => {
    const next = fields.find((f) => f.id === fieldId);
    const keep = form.agg !== "" && howReason(form.agg, next) === null;
    update({ fieldId, agg: keep ? form.agg : "" });
  };

  /* ---------------------------------------------------------------- live preview */
  const definition = canPreviewMetric(errors) ? toDefinition(form, parts) : null;
  const previewBody: Schemas["MetricPreviewRequest"] | null =
    definition === null
      ? null
      : {
          metric_type: form.mode,
          expression: definition,
          rule_ids: form.mode === "simple" ? form.ruleIds : [],
          time_field_id: form.mode === "simple" ? form.dateFieldId : null,
        };
  const previewKey = previewBody === null ? null : JSON.stringify(previewBody);
  const settledKey = useDebouncedValue(previewKey, PREVIEW_DELAY_MS);
  const preview = useQuery({
    queryKey: ["metric-preview", settledKey] as const,
    queryFn: () => previewMetric(JSON.parse(settledKey ?? "{}") as Schemas["MetricPreviewRequest"]),
    enabled: settledKey !== null && settledKey === previewKey,
    placeholderData: keepPreviousData,
    staleTime: 60_000,
    retry: false,
  });

  /* ---------------------------------------------------------------- save */
  const save = useMutation({
    mutationFn: (body: Schemas["MetricDraft"]) => saveMetric(metricId, body),
    onSuccess: (metric) => {
      onSaved(metric);
    },
    onError: (error) => {
      if (error instanceof ApiError && error.status === 409) {
        setProblem({ name: "A metric with this name already exists. Choose another name.", general: null });
        nameBox.current?.querySelector("input")?.focus();
      } else if (error instanceof ApiError && error.status === 422) {
        setProblem({ name: null, general: { title: "We couldn't save this metric.", message: error.message } });
      } else if (error instanceof ApiError && error.status === 403) {
        setProblem({
          name: null,
          general: { title: "We couldn't save this metric.", message: "Your role can view business logic but not change it. Ask an admin or a business reviewer." },
        });
      } else if (error instanceof ApiError && error.status === 404) {
        setProblem({
          name: null,
          general: { title: "We couldn't save this metric.", message: "This metric no longer exists. Close this panel and check the list." },
        });
      } else {
        const message =
          error instanceof ApiError && error.isNetwork
            ? "We couldn't reach the server. Check your connection and try again."
            : "Something went wrong on our side. Try again in a moment.";
        setProblem({ name: null, general: { title: "We couldn't save this metric.", message } });
      }
    },
  });

  const onSave = () => {
    setShowErrors(true);
    const def = metricValid(errors) ? toDefinition(form, parts) : null;
    if (def === null) {
      if (errors.name !== null) nameBox.current?.querySelector("input")?.focus();
      return;
    }
    const description = form.description.trim();
    const unit = form.unit.trim();
    save.mutate({
      name: form.name.trim(),
      description: description === "" ? null : description,
      metric_type: form.mode,
      expression: def,
      rule_ids: form.mode === "simple" ? form.ruleIds : [],
      time_field_id: form.mode === "simple" ? form.dateFieldId : null,
      unit: unit === "" ? null : unit,
      format: { style: form.format },
      desired_direction: form.direction,
    });
  };

  const footer = (requestClose: () => void) => (
    <>
      <Button variant="secondary" onClick={requestClose}>
        Cancel
      </Button>
      <Button onClick={onSave} loading={save.isPending} loadingLabel="Saving…">
        Save metric
      </Button>
    </>
  );

  const ratioOptions = (except: string) =>
    parts.filter((p) => p.id !== except).map((p) => ({ value: p.id, label: p.label }));

  return (
    <BuilderPanel metric signal={preview.dataUpdatedAt} title={title} dirty={dirty} onClose={onClose} widthClass={PANEL_WIDTH} footer={footer}>
      <div className="flex h-full min-h-0 flex-col md:flex-row">
        <div className="min-h-0 flex-1 overflow-y-auto px-6 py-5">
          <ol className="flex flex-col gap-6">
            <Step n={1} title="Name">
              <div ref={nameBox} className="grid gap-4 lg:grid-cols-2">
                <FormField label="Metric name" required error={problem.name ?? shown(errors.name)}>
                  {(control) => (
                    <TextInput
                      control={control}
                      value={form.name}
                      maxLength={200}
                      placeholder="e.g. Monthly orders"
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
            </Step>

            <Step n={2} title="What do you want to measure?">
              <div role="radiogroup" aria-label="Measure or divide" className="flex flex-wrap gap-x-6 gap-y-2">
                {(
                  [
                    ["simple", "Measure a column"],
                    ["ratio", "Divide one metric by another"],
                  ] as const
                ).map(([mode, label]) => (
                  <label key={mode} className="flex cursor-pointer items-center gap-2 text-sm text-text">
                    <input
                      type="radio"
                      name={`${ids}-mode`}
                      className="accent-brand"
                      checked={form.mode === mode}
                      onChange={() => {
                        update({ mode });
                      }}
                    />
                    {label}
                  </label>
                ))}
              </div>

              {form.mode === "simple" ? (
                <div className="flex flex-col gap-4">
                  <div className="grid gap-4 lg:grid-cols-2">
                    <FormField label="Table" error={shown(errors.table)}>
                      {(control) => (
                        <div className="flex flex-col gap-1">
                          <Select
                            control={control}
                            placeholder="Choose a table…"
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
                    <FormField label="Column" error={shown(errors.column)}>
                      {(control) => (
                        <Select
                          control={control}
                          placeholder="Choose a column…"
                          disabled={dataset === undefined}
                          options={fields.map((f) => ({ value: f.id, label: f.name }))}
                          value={form.fieldId}
                          onChange={(e) => {
                            setColumn(e.target.value);
                          }}
                        />
                      )}
                    </FormField>
                  </div>
                  {field?.additivity === "non_additive" && (
                    <p className="flex items-start gap-2 rounded-card border border-info-border bg-info-bg p-3 text-sm text-text-2">
                      <Info aria-hidden="true" className="mt-0.5 size-4 shrink-0 text-info" strokeWidth={1.75} />
                      {NON_ADDITIVE_TOTAL}
                    </p>
                  )}
                  <HowPicker
                    value={form.agg}
                    reason={(agg) => howReason(agg, field)}
                    error={shown(errors.how)}
                    onChange={(agg) => {
                      update({ agg });
                    }}
                  />
                </div>
              ) : (
                <div className="flex flex-col gap-2">
                  <div className="flex flex-wrap items-center gap-3">
                    <Select
                      className="min-w-[12rem] flex-1"
                      control={{ id: `${ids}-top`, describedBy: undefined, invalid: showErrors && errors.ratio !== null }}
                      aria-label="Metric to divide"
                      placeholder="Choose a metric…"
                      options={ratioOptions(form.denominatorId)}
                      value={form.numeratorId}
                      onChange={(e) => {
                        update({ numeratorId: e.target.value });
                      }}
                    />
                    <span aria-hidden="true" className="text-lg text-muted">
                      ÷
                    </span>
                    <Select
                      className="min-w-[12rem] flex-1"
                      control={{ id: `${ids}-bottom`, describedBy: undefined, invalid: showErrors && errors.ratio !== null }}
                      aria-label="Divide by"
                      placeholder="Choose a metric…"
                      options={ratioOptions(form.numeratorId)}
                      value={form.denominatorId}
                      onChange={(e) => {
                        update({ denominatorId: e.target.value });
                      }}
                    />
                  </div>
                  <p className="text-xs text-muted">Only metrics that measure a column can be divided.</p>
                  {shown(errors.ratio) !== null && <p className="text-sm text-err">{errors.ratio}</p>}
                </div>
              )}
            </Step>

            <Step n={3} title="Which records?">
              {form.mode === "ratio" ? (
                <p className="text-sm text-muted">Each metric you divide keeps its own business rules.</p>
              ) : (
                <div className="flex flex-col gap-1.5">
                  <Combobox
                    label="Which records?"
                    multiple
                    allowFreeText={false}
                    placeholder={dataset === undefined ? "Choose a table first" : "Add a business rule"}
                    options={tableRules.map((r) => {
                      const reason = ruleReason(r);
                      return reason === null
                        ? { value: r.id, label: r.name }
                        : { value: r.id, label: r.name, disabled: true, reason };
                    })}
                    value={form.ruleIds}
                    onChange={(ruleIds) => {
                      update({ ruleIds });
                    }}
                  />
                  <p className="text-xs text-muted">
                    {dataset !== undefined && tableRules.length === 0
                      ? "No business rules for this table yet: every record counts."
                      : "Leave empty to count every record."}
                  </p>
                </div>
              )}
            </Step>

            <Step n={4} title="Which date?">
              {form.mode === "ratio" ? (
                <p className="text-sm text-muted">Each metric you divide keeps its own date.</p>
              ) : (
                <div className="flex max-w-sm flex-col gap-1.5">
                  <Select
                    control={{ id: `${ids}-date`, describedBy: shown(errors.date) === null ? undefined : `${ids}-date-error`, invalid: shown(errors.date) !== null }}
                    aria-label="Which date?"
                    placeholder={dataset === undefined ? "Choose a table first" : "Choose a date column…"}
                    disabled={dataset === undefined}
                    options={dateFields.map((f) => ({ value: f.id, label: f.name }))}
                    value={form.dateFieldId}
                    onChange={(e) => {
                      update({ dateFieldId: e.target.value });
                    }}
                  />
                  {dataset !== undefined && dateFields.length === 0 && (
                    <p className="text-xs text-muted">This table has no date column, so it can't be shown by month.</p>
                  )}
                  <p id={`${ids}-date-error`} className="text-sm text-err empty:hidden">
                    {shown(errors.date) ?? ""}
                  </p>
                </div>
              )}
            </Step>

            <Step n={5} title="Unit and format">
              <div className="grid max-w-lg gap-4 sm:grid-cols-2">
                <FormField label="Unit" help="For example orders, ₹ or %.">
                  {(control) => (
                    <Combobox
                      control={control}
                      options={units.map((u) => ({ value: u }))}
                      value={form.unit}
                      placeholder="Type or choose"
                      onChange={(unit) => {
                        update({ unit });
                      }}
                    />
                  )}
                </FormField>
                <FormField label="Format">
                  {(control) => (
                    <Select
                      control={control}
                      options={FORMATS}
                      value={form.format}
                      onChange={(e) => {
                        update({ format: e.target.value as NumberFormat });
                      }}
                    />
                  )}
                </FormField>
              </div>
            </Step>

            <Step n={6} title="Is higher better?">
              <div role="radiogroup" aria-label="Is higher better?" className="flex flex-wrap gap-x-6 gap-y-2">
                {DIRECTIONS.map((d) => (
                  <label key={d.value} className="flex cursor-pointer items-center gap-2 text-sm text-text">
                    <input
                      type="radio"
                      name={`${ids}-direction`}
                      className="accent-brand"
                      checked={form.direction === d.value}
                      onChange={() => {
                        update({ direction: d.value });
                      }}
                    />
                    {d.label}
                  </label>
                ))}
              </div>
            </Step>
          </ol>
          {(problem.general !== null || (showErrors && !metricValid(errors))) && (
            <div className="mt-6 flex flex-col gap-3">
              {showErrors && !metricValid(errors) && (
                <p className="text-sm text-err">Some steps are missing or not right. Check the highlighted fields.</p>
              )}
              {problem.general !== null && (
                <Alert tone="err" role="alert" title={problem.general.title}>
                  <p>{problem.general.message}</p>
                </Alert>
              )}
            </div>
          )}
        </div>

        <aside className="shrink-0 border-t border-border bg-subtle px-6 py-5 md:w-[340px] md:overflow-y-auto md:border-t-0 md:border-l">
          <MetricPreviewBox
            ready={previewBody !== null}
            updating={previewKey !== settledKey || preview.isFetching}
            result={preview.data}
            error={preview.isError && !preview.isFetching ? preview.error : null}
            unit={form.unit.trim() === "" ? null : form.unit.trim()}
            onRetry={() => {
              void preview.refetch();
            }}
          />
        </aside>
      </div>
    </BuilderPanel>
  );
}

type HowPickerProps = {
  value: MetricAgg | "";
  reason: (agg: MetricAgg) => string | null;
  error: string | null;
  onChange: (agg: MetricAgg) => void;
};

/** Count · Count distinct · Total · Average · Min · Max; invalid ones say why on hover and focus. */
function HowPicker({ value, reason, error, onChange }: HowPickerProps) {
  const labelId = useId();
  return (
    <div className="flex flex-col gap-1.5">
      <span id={labelId} className="text-sm font-medium text-text-2">
        How
      </span>
      <div role="group" aria-labelledby={labelId} className="flex flex-wrap gap-2">
        {HOW.map(({ agg, label }) => {
          const why = reason(agg);
          const pressed = value === agg;
          const base = "inline-flex h-9 items-center rounded-card border px-3 text-sm transition-colors duration-150 focus-visible:outline-2 focus-visible:outline-brand";
          if (why !== null) {
            return (
              <Tooltip key={agg} content={why}>
                {(describedBy) => (
                  <button
                    type="button"
                    aria-pressed={false}
                    aria-disabled="true"
                    aria-describedby={describedBy}
                    className={`${base} cursor-not-allowed border-border bg-subtle text-faint`}
                  >
                    {label}
                  </button>
                )}
              </Tooltip>
            );
          }
          return (
            <button
              key={agg}
              type="button"
              aria-pressed={pressed}
              onClick={() => {
                onChange(agg);
              }}
              className={`${base} ${pressed ? "border-brand bg-brand-soft font-medium text-brand-text" : "border-border-strong bg-surface text-text-2 hover:bg-hover"}`}
            >
              {label}
            </button>
          );
        })}
      </div>
      {error !== null && <p className="text-sm text-err">{error}</p>}
    </div>
  );
}

type PreviewProps = {
  ready: boolean;
  updating: boolean;
  result: Schemas["MetricPreview"] | undefined;
  error: Error | null;
  unit: string | null;
  onRetry: () => void;
};

/** Spec: the latest complete month and a 6-month trend (with a text summary), within 2 seconds. */
function MetricPreviewBox({ ready, updating, result, error, unit, onRetry }: PreviewProps) {
  let body: ReactNode;
  if (!ready) {
    body = <p className="text-sm text-muted">Choose what to measure and the date to see the latest month and the trend.</p>;
  } else if (error !== null) {
    body = (
      <div className="flex flex-col gap-3">
        <p className="text-sm text-text-2">
          {error instanceof ApiError && error.status === 422
            ? error.message
            : error instanceof ApiError && error.code === "preview_timeout"
              ? "Calculating took too long on your database. Try again in a moment."
              : "We couldn't calculate this metric right now."}
        </p>
        <div>
          <Button variant="secondary" onClick={onRetry}>
            Try again
          </Button>
        </div>
      </div>
    );
  } else if (result === undefined) {
    body = (
      <div className="flex flex-col gap-3" aria-hidden="true">
        <Skeleton className="h-4 w-20" />
        <Skeleton className="h-8 w-32" />
        <Skeleton className="h-36 w-full" />
      </div>
    );
  } else {
    const shownUnit = unit ?? result.unit;
    body = (
      <div className={`flex flex-col gap-4 transition-opacity duration-150 ${updating ? "opacity-60" : ""}`}>
        <div className="flex flex-col gap-0.5">
          <p className="text-xs text-muted">Latest complete month</p>
          <p className="text-sm font-medium text-text-2">{formatPeriod(result.latest.period)}</p>
          <p data-testid="preview-value" className="text-3xl font-semibold tracking-tight text-text tabular-nums">
            {formatValue(result.latest.value, shownUnit)}
          </p>
        </div>
        <TrendChart trend={result.trend} unit={shownUnit} />
      </div>
    );
  }
  return (
    <section role="region" aria-label="Preview" className="flex flex-col gap-3">
      <div className="flex items-center justify-between gap-3">
        <p className="eyebrow">Preview</p>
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
