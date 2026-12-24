/** Answers that are not a normal result (section 8, cases 1 to 6). The sentences about data come from the server (UI-6). */
import { useEffect, useState } from "react";
import { ArrowRight, CircleHelp, Lock, RotateCcw, SearchX } from "lucide-react";
import type { ApiError } from "../../../api/client";
import { errorText } from "../../../api/errors";
import { Alert } from "../../../components/Alert";
import { EmptyState } from "../../../components/EmptyState";
import type { AnswerActions, Card } from "../answer/types";

const CLOSED = "This question can no longer be answered. Ask again.";

function useExpired(at: string | null | undefined): boolean {
  const end = at ? Date.parse(at) : Infinity;
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const left = end - Date.now();
    if (left > 0x7fffffff) return; // longer than a timer can wait, or no end
    const timer = setTimeout(() => {
      setNow(Date.now());
    }, Math.max(0, left) + 50);
    return () => {
      clearTimeout(timer);
    };
  }, [end]);
  return now >= end;
}

/** Case 1. One choice only; then, or after the end time, the buttons are closed (ASK-112). */
export function QuestionBack({ card, answered, clarify }: { card: Card; answered: boolean; clarify: AnswerActions["clarify"] }) {
  const [text, type] = useState("");
  const expired = useExpired(card.clarify_expires_at);
  const state = card.clarify_state_id;
  const closed = answered || expired || !state;
  return (
    <section className="box space-y-3" aria-label="Cephei asks you">
      <div className="row items-start">
        <CircleHelp size={18} aria-hidden="true" className="mt-0.5" />
        <h2>{card.clarify_question ?? card.message}</h2>
      </div>
      <div className="wrap" role="group" aria-label="Options">
        {(card.clarify_options ?? []).map((o, index) => (
          <button
            key={index}
            type="button"
            className="btn text-left"
            disabled={closed}
            onClick={() => {
              if (state) clarify(state, { index, label: o.label });
            }}
          >
            {o.label}
          </button>
        ))}
      </div>
      <form
        className="flex flex-col gap-2 sm:flex-row"
        onSubmit={(e) => {
          e.preventDefault();
          if (state && text.trim()) clarify(state, { text: text.trim() });
        }}
      >
        <input
          className="field"
          aria-label="Or say it in your own words"
          placeholder="Or say it in your own words"
          value={text}
          disabled={closed}
          onChange={(e) => {
            type(e.target.value);
          }}
        />
        <button className="primary shrink-0" disabled={closed || !text.trim()}>
          Send
        </button>
      </form>
      {!answered && closed && (
        <p role="status" className="sub">
          {CLOSED}
        </p>
      )}
    </section>
  );
}

/** Case 2. */
export function CannotAnswer({ card, ask }: { card: Card; ask: AnswerActions["ask"] }) {
  const offer = card.offered_alternative;
  return (
    <Alert
      tone="info"
      title="I cannot answer this"
      actions={
        offer && (
          <button
            type="button"
            className="btn text-left"
            onClick={() => {
              ask(offer);
            }}
          >
            {offer}
          </button>
        )
      }
    >
      {card.message && <p>{card.message}</p>}
    </Alert>
  );
}

/** Case 3. */
export function NoData({ card }: { card: Card }) {
  return (
    <section className="box" aria-label="No data">
      <EmptyState icon={SearchX} message={card.message ?? "No data found."} />
    </section>
  );
}

/** Case 6. The button asks a question that every user may ask. */
export function NoAccess({ card, ask }: { card: Card; ask: AnswerActions["ask"] }) {
  return (
    <section className="box" aria-label="No access">
      <EmptyState
        icon={Lock}
        message={card.message ?? "You have no access to this."}
        action={
          <button
            type="button"
            className="btn"
            onClick={() => {
              ask("What can I ask about?");
            }}
          >
            See what you can ask
            <ArrowRight size={13} aria-hidden="true" />
          </button>
        }
      />
    </section>
  );
}

/** The server goes on without the browser and stores the answer (PRG-7). This asks no question again. */
function Look({ look }: { look: () => Promise<boolean> }) {
  const [state, set] = useState<"" | "busy" | "none">("");
  return (
    <>
      <button
        type="button"
        className="primary"
        disabled={state === "busy"}
        onClick={() => {
          set("busy");
          look().then(
            (found) => { if (!found) set("none"); },
            () => { set("none"); },
          );
        }}
      >
        Look for the answer
      </button>
      {state === "none" && <span role="status">The answer is not ready yet. Look again in a moment.</span>}
    </>
  );
}

/** Case 5: the server answered with an error card, or did not answer at all. */
export function Failed({ card, error, reference, retry, look }: { card?: Card; error?: ApiError; reference?: string; retry: () => void; look?: AnswerActions["look"] }) {
  const closed = error?.code === "invalid_clarify_state";
  const lost = error?.code === "stream_broken"; // the server may have the answer (PRG-7)
  return (
    <Alert
      tone="err"
      role="alert"
      title="Something went wrong"
      actions={
        !closed && (
          <>
            {lost && look && <Look look={look} />}
            <button type="button" className="btn" onClick={retry}>
              <RotateCcw size={13} aria-hidden="true" />
              {lost ? "Ask again" : "Try again"}
            </button>
          </>
        )
      }
    >
      <p>{card?.message ?? errorText(error)}</p>
      {!lost && <p>Your question was not answered. No numbers are shown.</p>}
      {reference && <p className="wrap-anywhere">Reference for support: {reference}</p>}
    </Alert>
  );
}

/** An old answer after a loss of rights. The server gives no reason, so the screen gives none. */
export function AccessLost() {
  return (
    <section className="box row" aria-label="No access">
      <Lock size={16} aria-hidden="true" />
      <p>You no longer have access to this answer.</p>
    </section>
  );
}
