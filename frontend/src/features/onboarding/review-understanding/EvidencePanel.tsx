import { Database, Globe, MessageSquare } from "lucide-react";
import type { ReactNode } from "react";
import { chartSpec, sourceLabel, sources, type Card } from "./cards";
import { EvidenceChart } from "./EvidenceChart";
import { useReview } from "./reviewContext";

const MAX_SAMPLES = 10;

function Block({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="flex flex-col gap-2">
      <h4 className="eyebrow">{title}</h4>
      {children}
    </section>
  );
}

function detailText(value: unknown): string | null {
  if (typeof value === "string") return value;
  if (typeof value === "number" || typeof value === "boolean") return String(value);
  if (Array.isArray(value) && value.every((v) => typeof v === "string")) return value.join(", ");
  return null;
}

type EvidencePanelProps = {
  card: Card;
  heading?: boolean;
  wide?: boolean;
  /** Shown instead of the default small chart (Review 3 questions bring their own). */
  chart?: ReactNode;
};

/** Spec 5.4: why, numbers, masked samples, a small chart, the source and technical details. */
export function EvidencePanel({ card, wide = false, heading = true, chart: chartSlot }: EvidencePanelProps) {
  const { showTechnical } = useReview();
  const { why, numbers, samples } = card.evidence;
  const chart = chartSpec(card);
  const source = sourceLabel(card);
  const SourceIcon = sources(card).includes("web") ? Globe : sources(card).includes("user") ? MessageSquare : Database;
  const technical = Object.entries(card.evidence.details)
    .map(([key, value]) => [key.replace(/_/g, " "), detailText(value)] as const)
    .filter((entry): entry is readonly [string, string] => entry[1] !== null);

  return (
    <div className={wide ? "grid min-w-0 grid-cols-1 gap-4 wrap-anywhere [&>*]:min-w-0" : "flex flex-col gap-5"}>
      {why.length > 0 && (
        <Block title={heading ? "Why we think this" : "Why"}>
          <ul className="flex list-disc flex-col gap-1 pl-5 text-sm text-text-2">
            {why.map((line) => (
              <li key={line}>{line}</li>
            ))}
          </ul>
        </Block>
      )}
      {(numbers.length > 0 || samples.length > 0) && (
        <div className={wide && numbers.length > 0 && samples.length > 0 ? "grid gap-4 border-y border-border py-3 sm:grid-cols-2" : "contents"}>
          {numbers.length > 0 && (
            <Block title="Numbers">
              <ul className="flex flex-col gap-1 text-sm text-text tabular-nums">
                {numbers.map((line) => (
                  <li key={line}>{line}</li>
                ))}
              </ul>
            </Block>
          )}
          {samples.length > 0 && (
            <Block title="Sample values">
              <ul className="flex flex-wrap gap-1.5">
                {samples.slice(0, MAX_SAMPLES).map((value, i) => (
                  <li key={`${value}-${String(i)}`} className="rounded border border-border bg-subtle px-2 py-0.5 font-mono text-xs whitespace-pre-wrap wrap-anywhere text-text-2">
                    {value}
                  </li>
                ))}
              </ul>
            </Block>
          )}
        </div>
      )}
      {chartSlot}
      {chartSlot === undefined && chart !== null && (
        <Block title="Chart">
          <EvidenceChart chart={chart} />
        </Block>
      )}
      {source !== null && (
        <Block title="Where it came from">
          <p className="inline-flex items-center gap-1.5 text-sm text-text-2">
            <SourceIcon aria-hidden="true" className="size-4 text-muted" strokeWidth={1.75} />
            {source}
          </p>
        </Block>
      )}
      {showTechnical && (card.technical_name !== null || technical.length > 0) && (
        <details className="group rounded-card border border-border bg-subtle px-3 py-2">
          <summary className="cursor-pointer text-xs font-medium text-muted">Technical details</summary>
          <dl className="mt-2 grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 font-mono text-xs text-muted">
            {card.technical_name !== null && (
              <>
                <dt>name</dt>
                <dd className="break-all">{card.technical_name}</dd>
              </>
            )}
            {technical.map(([key, value]) => (
              <div key={key} className="contents">
                <dt>{key}</dt>
                <dd className="break-all">{value}</dd>
              </div>
            ))}
          </dl>
        </details>
      )}
    </div>
  );
}
