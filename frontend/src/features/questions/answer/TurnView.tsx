import type { ReactNode } from "react";
import { ArrowUpRight, Layers } from "lucide-react";
import type { ChatTurn } from "../ask/chats";
import { Alert } from "../../../components/Alert";
import { Progress } from "../progress/Progress";
import { AccessLost, Failed } from "../states/states";
import { AnswerCard } from "./AnswerCard";
import type { AnswerActions } from "./types";

/** The question of the user and the place of the answer under it. */
export function Turn({ question, askedAt, children }: { question: string; askedAt?: string | undefined; children: ReactNode }) {
  return (
    <div className="pb-7">
      <div className="mb-5 flex flex-col items-end gap-1">
        <p className="max-w-[88%] rounded-2xl rounded-tr-sm bg-brand-soft px-4 py-3 text-[15px] leading-6 whitespace-pre-wrap wrap-anywhere">
          {question}
        </p>
        {askedAt && <p className="text-xs text-muted">{askedAt}</p>}
      </div>
      <div className="flex items-start gap-3">
        <div aria-hidden="true" className="hidden size-8 shrink-0 place-items-center rounded-xl bg-brand text-on-brand sm:grid">
          <Layers size={17} />
        </div>
        <div className="min-w-0 flex-1 space-y-4">{children}</div>
      </div>
    </div>
  );
}

/** One question with its answers, in the order of the server (ASK-113). */
export function TurnView({ turn, last, actions }: { turn: ChatTurn; last: boolean; actions: AnswerActions }) {
  const { response } = turn;
  if (turn.hidden)
    return (
      <Turn question={turn.question} askedAt={turn.askedAt}>
        <AccessLost />
      </Turn>
    );
  if (turn.error)
    return (
      <Turn question={turn.question} askedAt={turn.askedAt}>
        <Failed error={turn.error} retry={actions.retry} look={actions.look} />
      </Turn>
    );
  if (!response)
    return (
      <Turn question={turn.question} askedAt={turn.askedAt}>
        <Progress lines={turn.lines} />
      </Turn>
    );
  const several = response.answers.length > 1;
  const left = response.overflow_clauses ?? [];
  const followUps = [...new Set(response.answers.flatMap((a) => a.follow_ups ?? []))];
  return (
    <Turn question={turn.question} askedAt={turn.askedAt}>
      {response.turn_summary && (
        <section className="box space-y-2" aria-label="Summary">
          <div className="cap">Summary</div>
          <p className="copy">{response.turn_summary}</p>
        </section>
      )}
      {response.answers.map((card, i) => (
        <article
          key={card.sub_question_id}
          aria-label={several ? "Answer " + String(i + 1) + ": " + card.question_span : "Answer"}
          className={"min-w-0 space-y-4 " + (several ? "box" : "")}
        >
          {several && (
            <div className="cap">
              {i + 1}. {card.question_span}
            </div>
          )}
          <AnswerCard
            card={card}
            turnId={response.turn_id}
            traceId={response.trace_id}
            answered={turn.answered === true}
            verdicts={turn.verdicts}
            old={turn.seq !== undefined}
            actions={actions}
            heading={several ? "h2" : "h1"}
          />
        </article>
      ))}
      {left.length > 0 && (
        <Alert tone="warn" title="Parts that were not answered">
          <ul className="list-disc space-y-1 pl-5">
            {left.map((x) => (
              <li key={x}>{x}</li>
            ))}
          </ul>
        </Alert>
      )}
      {last && followUps.length > 0 && (
        <div className="wrap noprint" role="group" aria-label="Follow-up questions">
          {followUps.map((q) => (
            <button
              key={q}
              type="button"
              className="btn rounded-full text-left text-xs"
              onClick={() => {
                actions.ask(q);
              }}
            >
              {q}
              <ArrowUpRight size={13} aria-hidden="true" />
            </button>
          ))}
        </div>
      )}
    </Turn>
  );
}
