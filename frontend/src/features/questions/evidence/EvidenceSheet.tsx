/** Step 12. Every time, cost, model and reason is the text of the server; nothing is added up here. */
import { ChevronDown } from "lucide-react";
import type { Schemas } from "../../../api/client";

type Step = Schemas["EvidenceStep"];

export function EvidenceSheet({ evidence }: { evidence?: Schemas["EvidenceReply"] }) {
  if (!evidence) return null;
  if (evidence.state === "hidden") return <p className="sub">You no longer have access to this answer.</p>;
  const groups = evidence.groups ?? [];
  const costs = groups.some((g) => g.steps?.some((s) => s.cost_text));
  const grid = costs ? "md:grid-cols-[1fr_115px_72px_126px]" : "md:grid-cols-[1fr_115px_126px]";
  return (
    <section aria-label="Evidence" className="min-w-0">
      <p className="mb-4 rounded-lg bg-brand-soft px-4 py-3 font-medium wrap-anywhere">{evidence.question}</p>
      <div className="split">
        <div>
          <h3>How this answer was built</h3>
          {evidence.parallel && <p className="sub mt-1">Some steps ran at the same time</p>}
        </div>
        <dl className="flex gap-6">
          {evidence.total_time_text && <Total label="Total time" value={evidence.total_time_text} />}
          {evidence.total_cost_text && <Total label="Total cost" value={evidence.total_cost_text} />}
        </dl>
      </div>
      <div aria-hidden="true" className={"mt-5 hidden rounded-lg bg-subtle px-3 py-2 text-xs font-medium text-muted md:grid " + grid}>
        <span>Step and selection</span>
        <span>Time</span>
        {costs && <span>Cost</span>}
        <span>Model</span>
      </div>
      {groups.map((group, g) => (
        <div key={group.sub_question_id ?? String(g)}>
          {groups.length > 1 && <h3 className="cap mt-4">{group.title}</h3>}
          <ol className="divide-y divide-border">
            {(group.steps ?? []).map((step, i) => (
              <li key={i}>
                <StepRow step={step} costs={costs} grid={grid} />
              </li>
            ))}
          </ol>
        </div>
      ))}
    </section>
  );
}

function Total({ label, value }: { label: string; value: string }) {
  return (
    <div>
      <dt className="text-xs text-muted">{label}</dt>
      <dd className="text-lg font-semibold text-brand">{value}</dd>
    </div>
  );
}

function StepRow({ step, costs, grid }: { step: Step; costs: boolean; grid: string }) {
  const cells = [
    ["Time", step.time_text],
    ...(costs ? [["Cost", step.cost_text ?? "Unknown"]] : []),
    ["Model", step.ai ? (step.model ?? "Unknown") : "No AI"],
  ];
  return (
    <details className="group">
      <summary className={"grid list-none gap-y-3 rounded-lg px-3 py-4 hover:bg-page md:items-center " + grid}>
        <span className="flex items-start gap-2 pr-3">
          <ChevronDown size={16} aria-hidden="true" className="mt-1 text-brand transition-transform group-open:rotate-180" />
          <span className="min-w-0">
            <strong className="font-medium">{step.title}</strong>
            {step.selection && <span className="mt-1 block text-xs text-muted wrap-anywhere">{step.selection}</span>}
          </span>
        </span>
        <span className="flex flex-wrap gap-x-4 gap-y-1 text-xs md:contents">
          {cells.map(([label, value]) => (
            <span key={label} className="min-w-0 wrap-anywhere">
              <span className="mb-1 block text-muted md:sr-only">{label}</span>
              <span>{value}</span>
            </span>
          ))}
        </span>
      </summary>
      <div className="mb-4 rounded-lg border-l-2 border-brand bg-page p-4 text-sm">
        <p>{step.why}</p>
        <dl className="mt-3 space-y-3">
          {(step.facts ?? []).map((fact, i) => (
            <div key={i}>
              <dt className="mb-1 text-xs font-semibold text-brand">{fact.label}</dt>
              <dd className="whitespace-pre-line wrap-anywhere">
                {fact.code ? (
                  <pre className="rounded-lg border border-border bg-surface p-3 text-xs leading-5 whitespace-pre-wrap wrap-anywhere">
                    <code>{fact.text}</code>
                  </pre>
                ) : (
                  fact.text
                )}
              </dd>
            </div>
          ))}
        </dl>
      </div>
    </details>
  );
}
