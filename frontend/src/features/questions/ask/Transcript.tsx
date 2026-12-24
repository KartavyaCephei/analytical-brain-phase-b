import { useLayoutEffect, useRef } from "react";
import { Activity } from "lucide-react";
import { TurnView } from "../answer/TurnView";
import { Older } from "../history/Older";
import { features } from "../shell/features";
import { answerClarify, ask, look, rated, retry, useChats, type ChatTurn } from "./chats";
import { Composer } from "./Composer";

/** One conversation with the box for the next question. */
export function Transcript({ id, turns, fromTop = false }: { id: string; turns: ChatTurn[]; fromTop?: boolean }) {
  const latest = useRef<HTMLDivElement>(null);
  const count = turns.length;
  const lastKey = turns.at(-1)?.key;
  const opened = useRef(lastKey);
  const older = useChats((s) => s.info[id]?.older);
  useLayoutEffect(() => {
    // Not when older turns come above: the last one stays the same.
    if (latest.current?.previousElementSibling && !(fromTop && lastKey === opened.current))
      latest.current.scrollIntoView({ block: "start", behavior: "instant" });
  }, [id, lastKey, fromTop]);
  const last = turns.at(-1);
  const busy = last !== undefined && !last.response && !last.error && !last.hidden;
  const scope = turns.findLast((t) => t.response)?.response?.answers.at(-1)?.scope_chips;
  return (
    <div role="region" aria-label="Chat transcript" className="mx-auto max-w-[850px] [overflow-anchor:none]">
      {features.history && typeof older === "number" && <Older key={older} id={id} before={older} />}
      {turns.map((t, i) => (
        <div key={t.key} ref={i === count - 1 ? latest : null} className="scroll-mt-36">
          <TurnView
            turn={t}
            last={i === count - 1}
            actions={{
              ask: (q) => void ask(id, q),
              ...(features.history ? { look: () => look(id, t.key) } : {}),
              rated: (target, verdict) => { rated(id, t.key, target, verdict); },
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
