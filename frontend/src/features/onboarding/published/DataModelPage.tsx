import { useState } from "react";
import { ListSearch } from "../../../components/ListSearch";
import { matches } from "../../../components/matches";
import { ArrowLeft, Layers } from "lucide-react";
import type { ReactNode } from "react";
import { Link } from "react-router";
import type { Schemas } from "../../../api/client";
import { useModelDatasets } from "../../../api/builders";
import { useModelJoins, useModelMetrics, useModelRules } from "../../../api/model";
import { Alert } from "../../../components/Alert";
import { UserMenu } from "../../../shell/UserMenu";
import { useSession } from "../../../state/session";

type Reviewed = { review_state: Schemas["ReviewState"] };

/** What the model holds: everything except what the reviewers turned down. */
function kept<T extends Reviewed>(items: readonly T[] | undefined): T[] {
  return (items ?? []).filter((item) => item.review_state !== "rejected");
}

function Section({ id, title, intro, count, children }: {
  id: string; title: string; intro: string; count: number | undefined; children: ReactNode;
}) {
  return (
    <section aria-labelledby={id} className="flex flex-col gap-3 border-t border-border pt-5">
      <header>
        <h2 id={id} className="text-lg font-semibold tracking-tight text-text">
          {title}
          {count !== undefined && <span className="ml-2 text-sm font-normal text-muted tabular-nums">{count}</span>}
        </h2>
        <p className="text-sm text-muted">{intro}</p>
      </header>
      {children}
    </section>
  );
}

function Items({ label, loading, empty, children }: { label: string; loading: boolean; empty: boolean; children: ReactNode }) {
  if (loading) return <p className="text-sm text-muted">Loading…</p>;
  if (empty) return <p className="text-sm text-muted">Nothing here yet.</p>;
  return <ul aria-label={label} className="divide-y divide-border">{children}</ul>;
}

function Item({ name, text, extra }: { name: string; text: string | null; extra?: string | undefined }) {
  return (
    <li className="flex flex-col gap-1 py-3 text-sm">
      <span className="font-medium text-text">{name}</span>
      {text !== null && text !== "" && <span className="text-text-2">{text}</span>}
      {extra !== undefined && <span className="text-xs text-muted">{extra}</span>}
    </li>
  );
}

/**
 * "Your data model": the published model in plain words, read-only. It sits outside the
 * onboarding steps, so it never looks like going back a step.
 */
export function DataModelPage() {
  const companyName = useSession((s) => s.companyName);
  const datasets = useModelDatasets();
  const metrics = useModelMetrics();
  const rules = useModelRules();
  const joins = useModelJoins();
  const tableName = new Map((datasets.data ?? []).map((d) => [d.id, d.name]));
  const [search, setSearch] = useState("");
  const allTables = datasets.data ?? [];
  const allMetrics = kept(metrics.data);
  const allRules = kept(rules.data);
  const allJoins = kept(joins.data);
  const keptTables = allTables.filter((d) => matches(search, d.name, d.description, d.technical_name, ...d.fields.map((f) => f.name)));
  const keptMetrics = allMetrics.filter((m) => matches(search, m.display_name, m.name, m.description));
  const keptRules = allRules.filter((r) => matches(search, r.name, r.description, tableName.get(r.dataset_id)));
  const keptJoins = allJoins.filter((j) => matches(search, j.from_name, j.to_name, j.description));
  const failed = datasets.isError || metrics.isError || rules.isError || joins.isError;

  return (
    <div className="flex min-h-dvh flex-col">
      <header className="sticky top-0 z-30 flex h-14 items-center gap-2 border-b border-border bg-surface px-4 md:gap-5 md:px-10">
        <p className="flex min-w-0 items-center gap-2 text-sm font-semibold tracking-tight">
          <Layers className="size-6 shrink-0 text-brand" aria-hidden="true" />
          <span className="truncate">{companyName ?? "Your data"}</span>
        </p>
        <div className="ml-auto flex shrink-0 items-center gap-1 md:gap-4">
          <UserMenu />
        </div>
      </header>
      <main className="mx-auto flex w-full max-w-[960px] flex-col gap-8 px-4 py-10 md:px-8">
        <div className="flex flex-col gap-3">
          <Link to="/onboarding/ready" className="inline-flex w-fit items-center gap-2 text-sm text-muted hover:text-text">
            <ArrowLeft aria-hidden="true" className="size-4" strokeWidth={1.75} />
            Back to your insights
          </Link>
          <h1 className="text-[32px] leading-[1.06] font-medium tracking-[-.05em] md:text-[40px]">Your data model</h1>
          <p className="max-w-2xl text-sm text-muted md:text-base">
            What we learned about your business: your tables, the numbers you track, the rules behind them and how
            your tables connect. This page is read-only.
          </p>
        </div>
        <ListSearch
          label="Search your data model"
          value={search}
          onChange={setSearch}
          shown={keptTables.length + keptMetrics.length + keptRules.length + keptJoins.length}
          total={allTables.length + allMetrics.length + allRules.length + allJoins.length}
        />
        {failed && <Alert tone="err" role="alert" title="We couldn't load all of your model. Please refresh the page." />}

        <Section id="model-tables" title="Your tables" intro="The data we use, in business terms." count={datasets.data ? keptTables.length : undefined}>
          <Items label="Tables" loading={datasets.isPending} empty={keptTables.length === 0}>
            {keptTables.map((d) => (
              <Item key={d.id} name={d.name} text={d.description} extra={`${String(d.fields.length)} columns`} />
            ))}
          </Items>
        </Section>

        <Section id="model-metrics" title="Your numbers" intro="The metrics you track and what each one means." count={metrics.data ? keptMetrics.length : undefined}>
          <Items label="Metrics" loading={metrics.isPending} empty={keptMetrics.length === 0}>
            {keptMetrics.map((m) => (
              <Item key={m.id} name={m.display_name ?? m.name} text={m.description} extra={m.unit ?? undefined} />
            ))}
          </Items>
        </Section>

        <Section id="model-rules" title="Business rules" intro="How your business decides what counts." count={rules.data ? keptRules.length : undefined}>
          <Items label="Business rules" loading={rules.isPending} empty={keptRules.length === 0}>
            {keptRules.map((r) => {
              const table = tableName.get(r.dataset_id);
              return <Item key={r.id} name={r.name} text={r.description} extra={table === undefined ? undefined : `Applies to ${table}`} />;
            })}
          </Items>
        </Section>

        <Section id="model-joins" title="How your tables connect" intro="Which tables link to each other." count={joins.data ? keptJoins.length : undefined}>
          <Items label="Connections" loading={joins.isPending} empty={keptJoins.length === 0}>
            {keptJoins.map((j) => (
              <Item key={j.id} name={`${j.from_name} → ${j.to_name}`} text={j.description} />
            ))}
          </Items>
        </Section>
      </main>
    </div>
  );
}
