import { useQuery } from "@tanstack/react-query";
import {
  fetchModelDrivers,
  fetchModelJoins,
  fetchModelHierarchies,
  fetchModelMetrics,
  fetchModelRules,
} from "../../../api/model";
import { fetchAllCards, useCatalogTables } from "../../../api/onboarding";
import { Check, ChevronRight, TriangleAlert } from "lucide-react";
import { useState } from "react";
import { fetchValidationResults } from "../../../api/validation";
import { InlineCatalog } from "./TableContext";
import { Drawer } from "../../../components/Drawer";
import { checks, reports } from "../../../mocks/analysisData";
import type { Schemas } from "../../../api/client";
import { agents } from "./agents";

type Job = Schemas["WorkingStep"];
const sections: Partial<Record<Job, Schemas["CardSection"]>> = {
  scan_tables: "tables",
  measure_tables: "tables",
  describe: "tables",
  personal_data: "privacy",
  data_problems: "issues",
  joins: "joins",
  rules: "rules",
  levels: "levels",
  metrics: "metrics",
  drivers: "drivers",
};

function useCards(job: Job, live: boolean) {
  const review = ["joins", "levels", "rules", "metrics", "drivers"].includes(job)
    ? 3
    : 2;
  // Keep partial results separate from the cache used by the final review.
  return useQuery({
    queryKey: ["working", "evidence", review],
    queryFn: () => fetchAllCards(review),
    enabled: sections[job] !== undefined,
    retry: false,
    // Items can be saved well after their own check ends (Review 2 is built after
    // Naming), so keep looking for as long as the run goes on.
    refetchInterval: live ? 5000 : false,
    gcTime: 0,
  });
}

function ReviewEvidence({
  job,
  running,
  live,
  brief,
}: {
  job: Job;
  running: boolean;
  live: boolean;
  brief?: boolean;
}) {
  const section = sections[job];
  const [search, setSearch] = useState("");
  const { data, isError, isLoading, refetch } = useCards(job, live);
  const cards = data?.items.filter((card) => card.section === section) ?? [];
  const matches = cards.filter((card) =>
    [card.technical_name, card.title, card.proposal]
      .join(" ")
      .toLowerCase()
      .includes(search.trim().toLowerCase()),
  );
  if (isLoading) return <p role="status">Loading available evidence…</p>;
  if (isError)
    return (
      <p className="mt-4 text-sm">
        Review details are unavailable.{" "}
        <button
          type="button"
          className="underline"
          onClick={() => {
            void refetch();
          }}
        >
          Retry
        </button>
      </p>
    );
  if (!cards.length)
    return (
      <p className="mt-4 text-sm text-muted">
        {running
          ? "Working… results appear here as soon as they are saved. This list refreshes on its own."
          : live
            ? "Nothing saved yet. Items can appear after the remaining checks finish."
            : "No review details are available for this check yet."}
      </p>
    );
  return (
    <>
      <h3 className={brief ? "text-sm text-muted" : "mt-5 font-medium"}>
        {brief ? "" : "Related review items · "}
        {cards.length}
        {brief ? (cards.length === 1 ? " item" : " items") : ""}
        {running ? " so far" : ""}
      </h3>
      {(!brief || cards.length > 8) && <input
        type="search"
        className="my-3 w-full rounded-lg border border-border p-3 text-sm"
        aria-label="Search review items"
        placeholder="Search available results"
        value={search}
        onChange={(e) => {
          setSearch(e.target.value);
        }}
      />}
      {!matches.length && <p className="text-sm">No matching items.</p>}
      <div className="max-h-96 overflow-y-auto">
      {matches.map((card) => (
        <article
          key={card.id}
          className="border-b border-border py-3 text-sm wrap-anywhere"
        >
          {!brief && (
            <code className="text-xs text-muted">{card.technical_name}</code>
          )}
          <h4 className="font-semibold">{card.title}</h4>
          {card.proposal && <p className="mt-1">{card.proposal}</p>}
          {(brief ? [] : [...card.evidence.why, ...card.evidence.numbers]).map((text, i) => (
            <p key={i} className="mt-2 text-muted">
              {text}
            </p>
          ))}
        </article>
      ))}
      </div>
    </>
  );
}

const units: Partial<Record<Job, string>> = {
  describe: "batches of tables",
  scan_tables: "tables",
  measure_tables: "tables",
  personal_data: "tables",
  data_problems: "tables",
};

function StepProgress({ step }: { step: Schemas["StepStatus"] }) {
  const total = step.total;
  // The backend can report more done than planned (Naming counts tables against batches).
  const done = total ? Math.min(step.done ?? 0, total) : (step.done ?? 0);
  return (
    <div className="my-4 rounded-xl bg-page p-4 text-sm">
      <div className="flex items-center justify-between">
        <strong className="capitalize">{step.state}</strong>
        {!!total && <span>{Math.round((done / total) * 100)}% complete</span>}
      </div>
      {!!total && (
        <>
          <div
            className="mt-2 h-1.5 overflow-hidden rounded-full bg-border"
            role="progressbar"
            aria-label={agents[step.step][0] + " progress"}
            aria-valuemin={0}
            aria-valuemax={total}
            aria-valuenow={done}
          >
            <div
              className="h-full bg-brand transition-all"
              style={{ width: String(Math.round((done / total) * 100)) + "%" }}
            />
          </div>
          <p className="mt-2">
            {done} of {total} {units[step.step] ?? "items"} done ·{" "}
            {Math.max(0, total - done - step.failed)} remaining · {step.failed}{" "}
            failed
          </p>
        </>
      )}
      {!total && step.state === "running" && (
        <p className="mt-1 text-muted">
          Started · waiting for the first part to finish
        </p>
      )}
    </div>
  );
}

/** Finding and measuring produce facts about tables, not review items: list those. */
function TableList() {
  const { data, isError, refetch } = useCatalogTables(
    { view: "all", q: "", groupBy: "business_area" },
    true,
  );
  if (isError)
    return (
      <button
        type="button"
        className="mt-2 text-sm underline"
        onClick={() => {
          void refetch();
        }}
      >
        Retry loading tables
      </button>
    );
  if (!data) return <p role="status">Loading tables…</p>;
  return (
    <ul className="mt-2 max-h-72 overflow-y-auto">
      {data.items
        .filter((t) => t.selected)
        .map((t) => (
          <li
            key={t.id}
            className="flex flex-wrap justify-between gap-x-4 border-b border-border py-2 text-sm"
          >
            <code className="text-xs wrap-anywhere">
              {t.table_name}
            </code>
            <span className="text-xs tabular-nums text-muted">
              {t.row_count?.toLocaleString("en-US") ?? "Unknown"} rows ·{" "}
              {t.column_count} columns
            </span>
          </li>
        ))}
    </ul>
  );
}

function StepResults({
  job,
  running,
  live,
}: {
  job: Job;
  running: boolean;
  live: boolean;
}) {
  return job === "scan_tables" || job === "measure_tables" ? (
    <TableList />
  ) : (
    <ReviewEvidence job={job} running={running} live={live} />
  );
}

export type Detail = {
  job: Job;
  title: string;
  access?: boolean;
  count?: number;
  focus?: number | undefined;
  step?: Schemas["StepStatus"] | undefined;
  summaryOnly?: boolean;
};

export function AnalysisDetails({
  job,
  title,
  access,
  count,
  focus,
  step,
  summaryOnly,
  close,
}: Detail & { close: () => void }) {
  const [search, setSearch] = useState("");
  if (access)
    return (
      <Drawer title={title} onClose={close}>
        <h3 className="font-semibold">What the agents can read</h3>
        <p className="mt-2 text-sm text-muted">
          Agents inspect table definitions, column types and counts to
          understand the data you selected.
        </p>
        <h3 className="mt-6 font-semibold">What stays unchanged</h3>
        <p className="mt-2 text-sm text-muted">
          The agents cannot write to the source database. Proposed business
          names and fixes are for review. They do not rename columns or update
          records.
        </p>
        <h3 className="mt-6 font-semibold">What this screen shows</h3>
        <p className="mt-2 text-sm text-muted">
          Field names, aggregate counts and suggested actions appear here.
          Personal values are omitted.
        </p>
      </Drawer>
    );
  const finding =
    count !== undefined &&
    (job === "personal_data" || job === "data_problems" || job === "describe");
  const entries =
    summaryOnly ||
    (import.meta.env.MODE !== "mocks" && import.meta.env.MODE !== "test")
      ? []
      : finding
        ? (reports[job]?.slice(0, count) ?? [])
        : (checks[job] ?? []);
  const matches = entries.filter((row) =>
    row.join(" ").toLowerCase().includes(search.trim().toLowerCase()),
  );
  const [name, description, Icon] = agents[job];
  return (
    <Drawer
      title={title}
      subtitle={
        summaryOnly ? "Analysis status" : "Demo snapshot · " + name + " agent"
      }
      onClose={close}
    >
      <div className="flex items-start gap-3 text-sm">
        <Icon className="mt-0.5 size-5 shrink-0" />
        {description}
      </div>
      {step && <StepProgress step={step} />}
      {finding && (
        <p className="mt-4 text-sm font-medium">{count} reported at opening</p>
      )}
      {summaryOnly ? (
        <StepResults job={job} running={step?.state === "running"} live />
      ) : entries.length === 0 ? (
        <p className="mt-4 text-sm">
          No findings reported yet. Open this list again as the run progresses.
        </p>
      ) : (
        <>
          {entries.length > 4 && (
            <input
              type="search"
              className="mt-4 w-full rounded-lg border border-border p-3 text-sm"
              aria-label="Search findings"
              placeholder="Search fields, checks or proposed actions"
              value={search}
              onChange={(e) => {
                setSearch(e.target.value);
              }}
            />
          )}
          {!finding && (
            <p className="my-3 text-xs text-muted">
              Example checks ·{" "}
              {step?.state === "pending"
                ? "planned"
                : step?.state === "done"
                  ? "complete"
                  : "field by field"}
            </p>
          )}
          {matches.length === 0 && (
            <p className="py-4 text-sm">No matching findings.</p>
          )}
          {matches.map(([source, result, why, action], i) => (
            <article
              key={source}
              className={
                "my-2 rounded-xl border p-4 text-sm " +
                (focus === i
                  ? "border-brand/40 bg-brand-soft"
                  : "border-border")
              }
            >
              <code className="block text-xs wrap-anywhere text-muted">
                {source}
              </code>
              <h3 className="mt-1 font-semibold">
                {finding && job === "describe" ? "Proposed name · " : ""}
                {result}
              </h3>
              <p className="mt-2 text-muted">{why}</p>
              <p className="mt-2 border-t border-border pt-2">{action}</p>
            </article>
          ))}
        </>
      )}
      <p className="mt-4 text-xs leading-relaxed text-muted">
        Read-only analysis. Suggested changes never edit the source database.
      </p>
    </Drawer>
  );
}

type Finding = { id: string; title: string; details: string; short: string };
const modelFindings: Partial<Record<Job, () => Promise<Finding[]>>> = {
  joins: async () =>
    (await fetchModelJoins()).map((j) => ({
      id: j.id,
      title: j.from_name + " → " + j.to_name,
      short: j.match_pct == null ? "" : String(j.match_pct) + "% match",
      details: [
        j.description,
        j.from_columns
          .map((col, i) => col + " → " + (j.to_columns[i] ?? "—"))
          .join(", "),
        j.join_type + " join",
        j.cardinality?.replaceAll("_", " "),
        j.match_pct == null ? null : String(j.match_pct) + "% match",
        j.fan_out_risk ? "Double counting risk" : null,
      ]
        .filter(Boolean)
        .join(" · "),
    })),
  levels: async () =>
    (await fetchModelHierarchies()).map((h) => ({
      id: h.id,
      title: h.name,
      short: h.levels.map((l) => l.name).join(" → "),
      details: h.levels.map((l) => l.name).join(" → "),
    })),
  metrics: async () =>
    (await fetchModelMetrics()).map((m) => ({
      id: m.id,
      title: m.display_name ?? m.name,
      short: m.description ?? "",
      details: [m.description, m.metric_type, m.unit, m.additivity]
        .filter(Boolean)
        .join(" · "),
    })),
  rules: async () =>
    (await fetchModelRules()).map((r) => ({
      id: r.id,
      title: r.name,
      short: r.description,
      details: [
        r.description,
        r.rule_type,
        String(r.used_by_metrics) + " linked metrics",
        r.effect_pct == null ? null : String(r.effect_pct) + "% affected",
      ]
        .filter(Boolean)
        .join(" · "),
    })),
  drivers: async () =>
    (await fetchModelDrivers()).map((d) => ({
      id: d.id,
      title: d.metric_name,
      short: d.explained_by
        .slice(0, 1)
        .map((e) => e.name + " " + (100 * e.share).toFixed(0) + "%")
        .join(""),
      details: [
        ...d.explained_by.map(
          (e) => e.name + " " + (100 * e.share).toFixed(1) + "%",
        ),
        ...d.outside_factors,
        ...d.compared_with,
      ].join(" · "),
    })),
};

function useModel(job: Job) {
  const fetch = modelFindings[job];
  return useQuery({
    queryKey: ["working", "model", job],
    queryFn: fetch ?? (() => Promise.resolve([])),
    enabled: !!fetch,
    retry: false,
    refetchInterval: 5000,
  });
}

function ModelFindings({ job }: { job: Job }) {
  const fetch = modelFindings[job];
  const result = useModel(job);
  if (!fetch) return null;
  if (result.isError)
    return (
      <button
        className="mt-2 text-sm underline"
        onClick={() => {
          void result.refetch();
        }}
      >
        Retry loading model details
      </button>
    );
  if (result.data && !result.data.length)
    return <p className="text-sm text-muted">Nothing found yet.</p>;
  return result.data?.map((item) => (
    <div
      key={item.id}
      className="mt-2 rounded-lg bg-page p-3 text-sm wrap-anywhere"
    >
      <strong className="font-medium">{item.title}</strong>
      <p className="mt-1 text-muted">{item.details}</p>
    </div>
  ));
}

function ValidationEvidence() {
  const results = useQuery({
    queryKey: ["working", "validation"],
    queryFn: fetchValidationResults,
    refetchInterval: 10000,
    retry: false,
  });
  return (
    <>
      {results.data?.items.map((item) => (
        <div key={item.case_id} className="border-b border-border py-3 text-sm">
          <strong>
            {item.period_start} – {item.period_end} · {item.state}
          </strong>
          <p>
            Expected {item.expected_value} · Calculated{" "}
            {item.actual_value ?? "Pending"} · Variance{" "}
            {item.variance_pct == null
              ? "Pending"
              : String(item.variance_pct) + "%"}
          </p>
          <p>{item.reason}</p>
        </div>
      ))}
      {!results.data?.items.length && (
        <p className="text-sm text-muted">
          No validation results available yet.
        </p>
      )}
    </>
  );
}

/** Each step in the user's words: what is happening, what it became, and why it matters. */
const plain: Record<Job, [doing: string, done: string, why: string]> = {
  scan_tables: [
    "Finding your tables",
    "We found your tables",
    "So we know what data you have.",
  ],
  measure_tables: [
    "Checking how complete your data is",
    "We checked how complete your data is",
    "We count rows and look for empty values.",
  ],
  personal_data: [
    "Looking for personal information",
    "We checked for personal information",
    "Names, phone numbers and emails stay hidden.",
  ],
  data_problems: [
    "Looking for things that need fixing",
    "We checked your data for problems",
    "You decide what to do about anything we find.",
  ],
  describe: [
    "Giving your tables and columns plain names",
    "We gave your tables and columns plain names",
    "So you don't have to read database names. You will check them next.",
  ],
  joins: [
    "Working out how your tables connect",
    "We worked out how your tables connect",
    "So numbers from different tables add up correctly.",
  ],
  levels: [
    "Finding your levels",
    "We found your levels",
    "Such as region, then distributor, then dealer.",
  ],
  rules: [
    "Suggesting your business rules",
    "We suggested your business rules",
    "Which records count towards your numbers.",
  ],
  metrics: [
    "Suggesting the numbers to track",
    "We suggested the numbers to track",
    "You will confirm how each one is worked out.",
  ],
  drivers: [
    "Finding what moves your numbers",
    "We found what moves your numbers",
    "What is worth looking at when a number changes.",
  ],
  check_numbers: [
    "Checking the numbers",
    "We checked the numbers",
    "We compare our totals with yours.",
  ],
};

const many = (n: number, one: string, several: string) =>
  String(n) + " " + (n === 1 ? one : several);

function headline(
  step: Schemas["StepStatus"],
  findings: Schemas["FindingCounts"] | undefined,
) {
  const [doing, done] = plain[step.step];
  if (step.state === "failed") return "We couldn't finish: " + doing.toLowerCase();
  if (step.state !== "done") return doing;
  const personal = findings?.personal_data_columns;
  const problems = findings?.data_problems;
  if (step.step === "personal_data" && personal)
    return many(personal, "column holds", "columns hold") + " personal information";
  if (step.step === "data_problems" && problems)
    return many(problems, "thing", "things") + " in your data to look at";
  if (step.step === "scan_tables" && step.total)
    return "We found " + many(step.total, "table", "tables");
  return done;
}

const readable = (name: string) =>
  name.replaceAll("_", " ").replace(/\b\w/g, (c) => c.toUpperCase());

/** The first few findings, shown on the screen itself so nothing needs a click. */
function Rows({ rows }: { rows: [key: string, title: string, note: string][] }) {
  return (
    <span className="mt-2 block">
      {rows.slice(0, 3).map(([key, title, note]) => (
        <span
          key={key}
          className="flex flex-wrap justify-between gap-x-4 border-t border-border py-1.5 text-sm"
        >
          <span className="font-medium wrap-anywhere">{title}</span>
          <span className="min-w-0 text-muted wrap-anywhere">{note}</span>
        </span>
      ))}
      {rows.length > 3 && (
        <span className="block border-t border-border pt-1.5 text-sm text-brand">
          + {rows.length - 3} more
        </span>
      )}
    </span>
  );
}

const Note = ({ text }: { text: string }) => (
  <span className="mt-2 block text-sm text-muted">{text}</span>
);

function useSelectedTables() {
  const { data } = useCatalogTables(
    { view: "all", q: "", groupBy: "business_area" },
    true,
  );
  return data?.items.filter((t) => t.selected) ?? [];
}

function TableRows() {
  const tables = useSelectedTables();
  return (
    <Rows
      rows={tables.map((t) => [
        t.id,
        readable(t.table_name),
        (t.row_count?.toLocaleString("en-US") ?? "Unknown") + " rows",
      ])}
    />
  );
}

function CardRows({ job, running, live }: { job: Job; running: boolean; live: boolean }) {
  const { data } = useCards(job, live);
  const cards = data?.items.filter((c) => c.section === sections[job]) ?? [];
  if (!cards.length)
    return running ? (
      <Note text="Nothing found yet. It appears here as soon as it is saved." />
    ) : live ? (
      <Note text="The list appears when this half of the analysis finishes." />
    ) : null;
  return (
    <Rows
      rows={cards.map((c) => {
        const table = c.technical_name?.split(".")[1];
        const note = table ? readable(table) : "";
        return [c.id, c.title, note === c.title ? "Table" : note];
      })}
    />
  );
}

function ModelRows({ job }: { job: Job }) {
  const { data } = useModel(job);
  if (!data?.length) return <Note text="Nothing found yet." />;
  return <Rows rows={data.map((f) => [f.id, f.title, f.short])} />;
}

function ValidationRows() {
  const { data } = useQuery({
    queryKey: ["working", "validation"],
    queryFn: fetchValidationResults,
    refetchInterval: 5000,
    retry: false,
  });
  if (!data?.items.length) return <Note text="No results yet." />;
  return (
    <Rows
      rows={data.items.map((i) => [
        i.case_id,
        "Expected " + i.expected_value,
        "We calculated " + (i.actual_value ?? "…"),
      ])}
    />
  );
}

function Preview({ step, live }: { step: Schemas["StepStatus"]; live: boolean }) {
  const job = step.step;
  if (job === "scan_tables" || job === "measure_tables") return <TableRows />;
  if (job === "check_numbers") return <ValidationRows />;
  if (modelFindings[job]) return <ModelRows job={job} />;
  return <CardRows job={job} running={step.state === "running"} live={live} />;
}

/** The user's own tables, while a step that reads them is running. */
function TablesBeingChecked() {
  const tables = useSelectedTables();
  if (!tables.length) return null;
  return (
    <div className="mt-4">
      <p className="text-sm font-medium">Your tables being checked</p>
      <ul className="mt-2 flex flex-wrap gap-2">
        {tables.map((t) => (
          <li key={t.id} className="rounded-md border border-border px-2 py-1 text-xs">
            {readable(t.table_name)}
          </li>
        ))}
      </ul>
    </div>
  );
}

/** Everything behind one step; only fetched and drawn once the user opens it. */
function FullDetails({
  step,
  live,
  catalog,
  label,
}: {
  step: Schemas["StepStatus"];
  live: boolean;
  catalog: boolean;
  label: string;
}) {
  const [open, setOpen] = useState(false);
  return (
    <details
      className="mt-3"
      onToggle={(e) => {
        setOpen(e.currentTarget.open);
      }}
    >
      <summary className="cursor-pointer text-sm font-medium text-brand">
        {label}
      </summary>
      <div className="mt-3">
        {(open || catalog) && (
          <StepBody step={step} live={live} catalog={catalog} />
        )}
      </div>
    </details>
  );
}

/** What one step found so far. `catalog`: this is the step that lists the tables. */
function StepBody({
  step,
  live,
  catalog,
}: {
  step: Schemas["StepStatus"];
  live: boolean;
  catalog: boolean;
}) {
  const job = step.step;
  if (catalog) return <InlineCatalog />;
  if (job === "scan_tables" || job === "measure_tables")
    return (
      <p className="text-sm text-muted">
        Every column is checked for empty and repeated values.
      </p>
    );
  if (job === "check_numbers") return <ValidationEvidence />;
  if (modelFindings[job]) return <ModelFindings job={job} />;
  return (
    <ReviewEvidence
      job={job}
      running={step.state === "running"}
      live={live}
      brief
    />
  );
}

function FinishedStep({
  step,
  title,
  live,
  catalog,
}: {
  step: Schemas["StepStatus"];
  title: string;
  live: boolean;
  catalog: boolean;
}) {
  const [open, setOpen] = useState(false);
  const ok = step.state === "done" && !step.failed;
  const Glyph = ok ? Check : TriangleAlert;
  return (
    <article aria-label={title} className="rounded-2xl border border-border bg-surface">
      <details
        className="group"
        onToggle={(e) => {
          setOpen(e.currentTarget.open);
        }}
      >
        <summary className="flex cursor-pointer list-none items-start gap-3 p-4">
          <span
            className={
              "grid size-7 shrink-0 place-items-center rounded-full " +
              (ok ? "bg-brand-soft text-brand" : "bg-subtle text-text")
            }
          >
            <Glyph className="size-4" />
          </span>
          <span className="min-w-0 flex-1">
            <strong className="block text-sm font-semibold">{title}</strong>
            <span className="block text-sm text-muted">
              {step.failed > 0
                ? String(step.failed) + " couldn't be checked"
                : plain[step.step][2]}
            </span>
            {!open && <Preview step={step} live={live} />}
          </span>
          <ChevronRight className="size-4 shrink-0 text-muted transition-transform group-open:rotate-90" />
        </summary>
        <div className="border-t border-border px-4 py-3">
          {(open || catalog) && (
            <StepBody step={step} live={live} catalog={catalog} />
          )}
        </div>
      </details>
    </article>
  );
}

export function EvidenceLog({
  steps,
  findings,
}: {
  steps: Schemas["StepStatus"][];
  findings: Schemas["FindingCounts"] | undefined;
}) {
  const live = steps.some((s) => s.state === "running" || s.state === "pending");
  const running = steps.filter((s) => s.state === "running");
  const finished = steps.filter((s) => s.state === "done" || s.state === "failed");
  const pending = steps.filter((s) => s.state === "pending");
  const tablesStep = steps.find(
    (s) =>
      s.state !== "pending" &&
      (s.step === "scan_tables" || s.step === "measure_tables"),
  )?.step;
  // Before the first review the run does not list the later steps yet.
  const next = [
    ...pending.map((s) => plain[s.step][0]),
    ...(steps.some((s) => s.step === "joins")
      ? []
      : [
          "Your review: check the names and findings",
          "How your tables connect, your rules and your numbers",
        ]),
  ];
  const card = "rounded-2xl border bg-surface";
  const heading = "px-1 text-sm font-semibold text-muted";
  return (
    <section aria-label="Analysis details" className="space-y-3">
      {running.map((s) => {
        const total = s.total;
        const done = total ? Math.min(s.done ?? 0, total) : 0;
        return (
          <article
            key={s.step}
            aria-label={headline(s, findings)}
            className={card + " border-brand p-5 sm:p-6"}
          >
            <p className="text-xs font-semibold tracking-wide text-brand uppercase">
              Happening now · step {steps.indexOf(s) + 1} of {steps.length}
            </p>
            <h3 className="mt-1 text-lg font-semibold tracking-tight">
              {headline(s, findings)}
            </h3>
            <p className="mt-1 text-sm text-muted">{plain[s.step][2]}</p>
            {!!total && (
              <>
                <div
                  className="mt-3 h-2 overflow-hidden rounded-full bg-border"
                  role="progressbar"
                  aria-label={headline(s, findings)}
                  aria-valuemin={0}
                  aria-valuemax={total}
                  aria-valuenow={done}
                >
                  <div
                    className="h-full bg-brand transition-all"
                    style={{ width: String((100 * done) / total) + "%" }}
                  />
                </div>
                <p className="mt-2 text-sm tabular-nums">
                  {done} of {total}{" "}
                  {s.step === "describe" ? "groups" : "tables"} done
                  {s.failed > 0 &&
                    " · " + String(s.failed) + " couldn't be checked"}
                </p>
              </>
            )}
            {!modelFindings[s.step] && s.step !== "check_numbers" && (
              <TablesBeingChecked />
            )}
            {s.step !== "scan_tables" && s.step !== "measure_tables" && (
              <div className="mt-4">
                <p className="text-sm font-medium">Found so far</p>
                <Preview step={s} live={live} />
              </div>
            )}
            <FullDetails
              step={s}
              live={live}
              catalog={s.step === tablesStep}
              label="Show everything"
            />
          </article>
        );
      })}
      {!!finished.length && <h2 className={heading}>Done so far</h2>}
      {finished.map((s) => (
        <FinishedStep
          key={s.step}
          step={s}
          title={headline(s, findings)}
          live={live}
          catalog={s.step === tablesStep}
        />
      ))}
      {!!next.length && (
        <>
          <h2 className={heading}>Coming next</h2>
          <ul
            aria-label="Coming next"
            className={card + " divide-y divide-border border-border px-4"}
          >
            {next.map((text) => (
              <li key={text} className="py-3 text-sm text-muted">
                {text}
              </li>
            ))}
          </ul>
        </>
      )}
    </section>
  );
}
