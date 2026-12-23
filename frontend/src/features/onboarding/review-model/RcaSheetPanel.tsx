import { Select } from "../../../components/Select";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { CalendarDays, Check, CircleSlash, Plus, RotateCw, TriangleAlert } from "lucide-react";
import { useId, useState, type ReactNode } from "react";
import { useModelDatasets } from "../../../api/builders";
import type { Schemas } from "../../../api/client";
import { approveRcaSheet, rcaSheetKey, updateRcaSheet, useRcaSheet, type RcaSheet } from "../../../api/rcaSheet";
import { Alert } from "../../../components/Alert";
import { Button } from "../../../components/Button";
import { StatusPill } from "../../../components/StatusPill";
import { SeasonChart } from "./charts/SeasonChart";
import { FieldPicker } from "./FieldPicker";
import { MONTHS } from "./rcaFormat";
import { useModel } from "./modelContext";

const NOT_SET = "";

const REASON_TEXT: Record<Schemas["RcaSheetBlockedCut"]["reason"], string> = {
  "personal data": "personal data, never used",
  ID: "an ID, too detailed",
  "too many values": "too many values",
  "too few values": "too few values",
};

const ADDITIVITY_TEXT: Record<string, string> = {
  additive: "can be added up",
  semi_additive: "can be added up, except over time",
  non_additive: "can't be added up",
};

function Section({ title, children }: { title: string; children: ReactNode }) {
  const id = useId();
  return (
    <section aria-labelledby={id} className="grid gap-1.5 sm:grid-cols-[12rem_minmax(0,1fr)] sm:gap-4">
      <h4 id={id} className="text-sm text-muted">
        {title}
      </h4>
      <div className="flex flex-col gap-2 text-sm text-text">{children}</div>
    </section>
  );
}

function Empty({ children }: { children: ReactNode }) {
  return <p className="text-sm text-text-2">{children}</p>;
}

function monthList(months: readonly number[]): string {
  return months.map((m) => MONTHS[m - 1] ?? "").filter((m) => m !== "").join(", ");
}

function cutDetail(cut: Schemas["RcaSheetCut"]): string | null {
  const parts: string[] = [];
  if (cut.via_table !== null) parts.push(`via ${cut.via_table}`);
  if (cut.hierarchy_name !== null) {
    parts.push(cut.level === null ? cut.hierarchy_name : `${cut.hierarchy_name}, level ${String(cut.level)}`);
  }
  return parts.length === 0 ? null : parts.join(" · ");
}

/** "Add a column": the user picks a column of their own to split this metric by. */
function AddCut({ sheet, disabled, onAdd }: { sheet: RcaSheet; disabled: boolean; onAdd: (fieldId: string) => void }) {
  const datasets = useModelDatasets();
  const [open, setOpen] = useState(false);
  const [picked, setPicked] = useState<string | null>(null);
  const known = new Set([...sheet.allowed_cuts, ...sheet.blocked_cuts].map((c) => c.field_id));
  const taken = picked !== null && known.has(picked);
  if (!open) {
    return (
      <Button
        variant="secondary"
        icon={Plus}
        className="h-8 self-start px-2.5"
        disabled={disabled}
        onClick={() => {
          setOpen(true);
        }}
      >
        Add a column
      </Button>
    );
  }
  return (
    <div className="flex flex-col gap-2">
      <FieldPicker label="Split by" datasets={datasets.data ?? []} value={picked} onChange={setPicked} />
      {taken && <p className="text-xs text-muted">This column is already in the list above.</p>}
      <div className="flex gap-2">
        <Button
          icon={Check}
          className="h-8 px-2.5"
          disabled={disabled || picked === null || taken}
          onClick={() => {
            if (picked === null) return;
            onAdd(picked);
            setPicked(null);
            setOpen(false);
          }}
        >
          Add
        </Button>
        <Button
          variant="secondary"
          className="h-8 px-2.5"
          onClick={() => {
            setPicked(null);
            setOpen(false);
          }}
        >
          Cancel
        </Button>
      </div>
    </div>
  );
}

function Cuts({ sheet, disabled, onChange }: { sheet: RcaSheet; disabled: boolean; onChange: (ids: string[]) => void }) {
  const selected = sheet.allowed_cuts.filter((c) => c.selected).map((c) => c.field_id);
  const add = (
    <AddCut
      sheet={sheet}
      disabled={disabled}
      onAdd={(id) => {
        onChange([...selected, id]);
      }}
    />
  );
  if (!sheet.cuts_checked && sheet.blocked_cuts.length === 0 && sheet.allowed_cuts.length === 0) {
    return (
      <div className="flex flex-col gap-2">
        <Empty>We haven&apos;t checked how this metric can be split yet.</Empty>
        {!disabled && add}
      </div>
    );
  }
  return (
    <div className="flex flex-col gap-2">
    <ul className="flex flex-wrap gap-2" aria-label="Ways to split this metric">
      {sheet.allowed_cuts.map((cut) => {
        const detail = cutDetail(cut);
        return (
          <li key={cut.field_id}>
            <label
              className={`inline-flex cursor-pointer items-center gap-2 rounded-full border px-3 py-1 text-sm ${
                cut.selected ? "border-brand bg-hover text-text" : "border-border text-text-2"
              }`}
            >
              <input
                type="checkbox"
                className="size-4 accent-brand"
                checked={cut.selected}
                disabled={disabled}
                onChange={() => {
                  onChange(cut.selected ? selected.filter((id) => id !== cut.field_id) : [...selected, cut.field_id]);
                }}
              />
              {cut.name}
              {detail !== null && <span className="text-xs text-muted">({detail})</span>}
            </label>
          </li>
        );
      })}
      {sheet.blocked_cuts.map((cut) => (
        <li key={cut.field_id}>
          <label
            className="inline-flex cursor-not-allowed items-center gap-2 rounded-full border border-dashed border-border px-3 py-1 text-sm text-muted opacity-70"
            title={`Can't be used: ${REASON_TEXT[cut.reason]}`}
          >
            <input type="checkbox" className="size-4" checked={false} disabled readOnly />
            <CircleSlash aria-hidden="true" className="size-3.5" strokeWidth={2} />
            {cut.name}
            <span className="text-xs">({REASON_TEXT[cut.reason]})</span>
          </label>
        </li>
      ))}
    </ul>
    {!disabled && add}
    </div>
  );
}

function Additivity({ sheet }: { sheet: RcaSheet }) {
  const { current, expected, mismatch } = sheet.additivity;
  if (current === null && expected === null) return <Empty>We haven&apos;t checked this yet.</Empty>;
  const word = ADDITIVITY_TEXT[current ?? expected ?? ""] ?? "unknown";
  return (
    <>
      <p>Across zones and products, this metric {word}.</p>
      {mismatch && expected !== null && (
        <p role="note" className="inline-flex items-start gap-1.5 text-warn">
          <TriangleAlert aria-hidden="true" className="mt-0.5 size-4 shrink-0" strokeWidth={2} />
          <span>
            The data suggests it {ADDITIVITY_TEXT[expected]}. Edit the metric to fix how it&apos;s calculated, or
            approve to keep it as it is.
          </span>
        </p>
      )}
    </>
  );
}

function Season({ season }: { season: Schemas["Season"] | null }) {
  if (season === null) return <Empty>Not enough history for a season check.</Empty>;
  if (!season.seasonal) return <p>No clear season (checked over {season.years} years).</p>;
  return (
    <>
      <p className="flex flex-wrap items-center gap-2">
        <span className="inline-flex items-center gap-1 rounded-full bg-hover px-2 py-0.5 text-xs font-medium text-text">
          <CalendarDays aria-hidden="true" className="size-3.5" strokeWidth={2} />
          Seasonal
        </span>
        {season.peak_months.length > 0 && <span>Usually high in {monthList(season.peak_months)}</span>}
        {season.low_months.length > 0 && <span>· low in {monthList(season.low_months)}</span>}
      </p>
      <SeasonChart season={season} />
    </>
  );
}

function SheetBody({ sheet, metricId }: { sheet: RcaSheet; metricId: string }) {
  const { canReview } = useModel();
  const queryClient = useQueryClient();
  const entityId = useId();
  const save = useMutation({
    mutationFn: (body: Schemas["RcaSheetUpdate"]) => updateRcaSheet(metricId, body),
    onSuccess: (data) => {
      queryClient.setQueryData(rcaSheetKey(metricId), data);
    },
  });
  const approve = useMutation({
    mutationFn: () => approveRcaSheet(metricId),
    onSuccess: (data) => {
      queryClient.setQueryData(rcaSheetKey(metricId), data);
    },
  });
  const busy = save.isPending || approve.isPending;
  const failed = save.error ?? approve.error;

  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h4 className="text-base font-semibold text-text">How to explain {sheet.display_name}</h4>
        <StatusPill status={sheet.sheet_state} />
      </div>

      <Section title="Who it's about">
        <label htmlFor={entityId} className="sr-only">
          Who {sheet.display_name} is about
        </label>
        <Select
          id={entityId}
          className="max-w-sm"
          value={sheet.entity?.field_id ?? NOT_SET}
          disabled={!canReview || busy}
          options={[
            { value: NOT_SET, label: "Not set" },
            ...sheet.entity_options.map((f) => ({
              value: f.field_id,
              label: f.table === null ? f.name : `${f.name} (${f.table})`,
            })),
          ]}
          onChange={(e) => {
            save.mutate({ entity_field_id: e.target.value === NOT_SET ? null : e.target.value });
          }}
        />
        {sheet.entity_reason !== null && <p className="text-text-2">{sheet.entity_reason}</p>}
      </Section>

      <Section title="Can be split by">
        <Cuts
          sheet={sheet}
          disabled={!canReview || busy}
          onChange={(ids) => {
            save.mutate({ allowed_field_ids: ids });
          }}
        />
      </Section>

      <Section title="Made up of">
        {sheet.formula === null ? <Empty>No formula found for this metric.</Empty> : <p>{sheet.formula.chain}</p>}
      </Section>

      <Section title="Adding up">
        <Additivity sheet={sheet} />
      </Section>

      <Section title="Normal change">
        {sheet.noise === null ? (
          <Empty>Not enough history to know the normal change.</Empty>
        ) : (
          <p>
            Normal change ±{Math.round(sheet.noise * 1000) / 10}% a month
            {sheet.noise_months !== null && ` (from ${String(sheet.noise_months)} months)`}. Smaller moves are not worth
            explaining.
          </p>
        )}
      </Section>

      <Section title="Season">
        <Season season={sheet.season} />
      </Section>

      <Section title="Usual cuts">
        {sheet.drivers.length === 0 ? (
          <Empty>We haven&apos;t ranked the usual cuts yet.</Empty>
        ) : (
          <ol className="flex list-decimal flex-col gap-1 pl-5" aria-label="Usual cuts, strongest first">
            {sheet.drivers.map((d) => (
              <li key={d.driver_id}>
                {d.name}
                {d.strength !== null && (
                  <span className="text-text-2"> · explains {Math.round(d.strength * 100)}% of changes</span>
                )}
              </li>
            ))}
          </ol>
        )}
      </Section>

      {failed !== null && (
        <Alert tone="err" role="alert" title="We couldn't save that.">
          <p>{failed.message}</p>
        </Alert>
      )}

      {canReview && (
        <div className="flex justify-end">
          <Button
            icon={Check}
            className="h-9"
            disabled={busy}
            onClick={() => {
              approve.mutate();
            }}
          >
            Approve sheet
          </Button>
        </div>
      )}
    </div>
  );
}

/** Review 3: "How to explain this metric", the rulebook step 11 proposed for one metric (O4). */
export function RcaSheetPanel({ metricId }: { metricId: string }) {
  const sheet = useRcaSheet(metricId);
  if (sheet.isPending) {
    return (
      <p role="status" className="text-sm text-text-2">
        Loading how to explain this metric…
      </p>
    );
  }
  if (sheet.isError) {
    return (
      <Alert
        tone="err"
        role="alert"
        title="We couldn't load how to explain this metric."
        actions={
          <Button
            variant="secondary"
            icon={RotateCw}
            onClick={() => {
              void sheet.refetch();
            }}
          >
            Retry
          </Button>
        }
      >
        <p>Check your connection and try again.</p>
      </Alert>
    );
  }
  return <SheetBody sheet={sheet.data} metricId={metricId} />;
}
