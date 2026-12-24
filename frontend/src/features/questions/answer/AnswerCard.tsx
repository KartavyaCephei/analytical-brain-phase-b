import { useState } from "react";
import { Copy, Printer } from "lucide-react";
import { Alert } from "../../../components/Alert";
import { PinButton, type PinSource } from "../boards/PinButton";
import { ChartCard } from "../charts/ChartCard";
import { ExtraBlocks } from "../saved/ExtraBlocks";
import { SortedTable } from "../saved/SortedTable";
import { CannotAnswer, Failed, NoAccess, NoData, QuestionBack } from "../states/states";
import { AnswerTable } from "./AnswerTable";
import { Feedback } from "./Feedback";
import { headlineOf } from "./headline";
import { HowMade } from "./HowMade";
import { Kpis } from "./Kpis";
import { Benchmark, LevelDown, Notes, Notices, Warnings } from "./Result";
import type { AnswerActions, Card } from "./types";

type Props = { card: Card; turnId: string; traceId: string; answered: boolean; old?: boolean; verdicts?: Record<string, string> | undefined; actions: AnswerActions; heading?: "h1" | "h2" };
type Tables = NonNullable<Card["tables"]>;

/** `source`: only the tables of `tables` can be pinned and sorted by the server, not the further ones. */
function Tables({ tables, source }: { tables: Tables; source?: Pick<PinSource, "turnId" | "cardId"> | undefined }) {
  return tables.map((t, i) => {
    if (!t.data) return null;
    const table = { label: t.title, data: t.data, truncated: t.truncated, totals: t.grand_total_text ?? null };
    return (
      <section key={i} aria-label={t.title}>
        <div className="split mt-5 mb-2">
          <h3>{t.title}</h3>
          {source && <PinButton {...source} list="tables" index={i} label={t.title} />}
        </div>
        {source ? <SortedTable {...source} index={i} {...table} /> : <AnswerTable {...table} />}
      </section>
    );
  });
}

function CopyAnswer({ text }: { text: string }) {
  const [state, set] = useState("");
  return (
    <>
      <span role="status" className="sub">
        {state}
      </span>
      <button
        type="button"
        title="Copy answer"
        className="icon"
        onClick={() => {
          // `clipboard` is missing on a page without https
          const clipboard = navigator.clipboard as Clipboard | undefined;
          (clipboard?.writeText(text) ?? Promise.reject(new Error("no clipboard"))).then(
            () => { set("Copied"); },
            () => { set("Copy is not available"); },
          );
        }}
      >
        <Copy size={15} aria-hidden="true" />
      </button>
    </>
  );
}

function Result({ card, turnId, old = false, verdicts, actions, heading: Heading = "h1" }: Props) {
  const headline = headlineOf(card);
  const overflow = card.overflow_tables ?? [];
  const copy = [headline, card.narrative].filter(Boolean).join("\n");
  const rated = card.route !== "acknowledge";
  // Only a data answer can be pinned, sorted by the server and have extra blocks.
  const source = card.route === "data" && (card.status === "ok" || card.status === "partial") ? { turnId, cardId: card.sub_question_id } : undefined;
  return (
    <>
      {card.status === "partial" && (
        <Alert tone="warn" title="Only a part of your question was found">
          {card.message && <p>{card.message}</p>}
        </Alert>
      )}
      <div>
        {(card.scope_line ?? card.fixed_period) && (
          <div className="wrap mb-4 text-xs text-muted">
            {card.scope_line}
            {card.fixed_period && <span className="rounded-md bg-subtle px-2 py-0.5">Fixed dates</span>}
          </div>
        )}
        {headline && <Heading className="display text-[clamp(26px,3vw,42px)]! wrap-anywhere">{headline}</Heading>}
        {card.narrative && <p className="copy mt-3 whitespace-pre-line">{card.narrative}</p>}
        {card.status === "ok" && card.message && <p className="copy mt-3">{card.message}</p>}
      </div>
      {card.narrative_notice && <Alert tone="info" title={card.narrative_notice} />}
      <Warnings card={card} />
      <Notices card={card} />
      <Kpis
        cards={card.kpi_cards ?? []}
        {...(source ? { action: (v, i) => <PinButton {...source} list="kpi_cards" index={i} label={v.title} /> } : {})}
      />
      {(card.charts ?? []).map((v, i) => (
        <ChartCard key={i} visual={v} action={source && ((kind) => <PinButton key={kind} {...source} list="charts" index={i} label={v.title} {...(kind ? { chartKind: kind } : {})} />)} />
      ))}
      <Benchmark card={card} />
      <Tables tables={card.tables ?? []} source={source} />
      {overflow.length > 0 && (
        <details>
          <summary className="font-medium">More tables ({overflow.length})</summary>
          <Tables tables={overflow} />
        </details>
      )}
      <LevelDown card={card} ask={actions.ask} />
      {source && <ExtraBlocks {...source} old={old} />}
      <Notes card={card} />
      <div className="split border-t border-border pt-3">
        <HowMade card={card} />
        <div className="row noprint ml-auto">
          {copy && <CopyAnswer text={copy} />}
          <button
            type="button"
            className="icon"
            title="Print answer"
            onClick={() => {
              window.print();
            }}
          >
            <Printer size={16} aria-hidden="true" />
          </button>
        </div>
      </div>
      {rated && <Feedback turnId={turnId} targetId={card.verdict_target_id} stored={verdicts?.[card.verdict_target_id]} onRated={(v) => { actions.rated?.(card.verdict_target_id, v); }} />}
    </>
  );
}

export function AnswerCard(props: Props) {
  const { card, traceId, actions } = props;
  switch (card.status) {
    case "clarify":
      return <QuestionBack card={card} answered={props.answered} clarify={actions.clarify} />;
    case "not_covered":
      return <CannotAnswer card={card} ask={actions.ask} />;
    case "policy_denied":
      return <NoAccess card={card} ask={actions.ask} />;
    case "error":
    case "schema_drift":
      return <Failed card={card} reference={traceId} retry={actions.retry} />;
    case "empty":
      return (
        <>
          <NoData card={card} />
          <Warnings card={card} />
          <Notes card={card} />
        </>
      );
    default:
      return <Result {...props} />;
  }
}
