import { useLayoutEffect, useRef } from "react";
import { Activity } from "lucide-react";
import { TurnView } from "../answer/TurnView";
import { answerClarify, ask, retry, type ChatTurn } from "./chats";
import { Composer } from "./Composer";

/** One conversation with the box for the next question. */
export function Transcript({ id, turns, fromTop = false }: { id: string; turns: ChatTurn[]; fromTop?: boolean }) {
  const latest = useRef<HTMLDivElement>(null);
  const count = turns.length;
  const opened = useRef(count);
  useLayoutEffect(() => {
    if (count > 1 && !(fromTop && count === opened.current)) latest.current?.scrollIntoView({ block: "start", behavior: "instant" });
  }, [id, count, fromTop]);
  const last = turns.at(-1);
  const busy = last !== undefined && !last.response && !last.error && !last.hidden;
  const scope = turns.findLast((t) => t.response)?.response?.answers.at(-1)?.scope_chips;
  return (
    <div role="region" aria-label="Chat transcript" className="mx-auto max-w-[850px] [overflow-anchor:none]">
      {turns.map((t, i) => (
        <div key={t.key} ref={i === count - 1 ? latest : null} className="scroll-mt-36">
          <TurnView
            turn={t}
            last={i === count - 1}
            actions={{
              ask: (q) => void ask(id, q),
              retry: () => void retry(id, t.key),
              clarify: (state, reply) => void answerClarify(id, t.key, state, reply),
            }}
          />
        </div>
      ))}
      <div className="noprint sticky bottom-0 z-30 bg-gradient-to-t from-page from-75% pt-4 pb-4">
        {busy ? (
          <div className="row rounded-xl border border-border bg-surface p-4 text-muted">
            <Activity className="animate-pulse" size={16} aria-hidden="true" />
            Preparing your answer…
          </div>
        ) : (
          <Composer follow {...(scope ? { scope } : {})} send={(q) => void ask(id, q)} />
        )}
      </div>
    </div>
  );
}
