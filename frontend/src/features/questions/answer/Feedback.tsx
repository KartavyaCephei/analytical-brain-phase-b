import { useState } from "react";
import { Check, X } from "lucide-react";
import { api } from "../../../api/client";
import { errorText } from "../../../api/errors";

type Verdict = "correct" | "wrong";

/** The test page also stores reasons, such as "wrong_number"; here they are "wrong". */
const chosen = (stored: string | undefined): Verdict | null =>
  stored === "correct" ? "correct" : stored?.startsWith("wrong") ? "wrong" : null;

/** Correct or wrong, for one card (ASK-114). A second click on the chosen one takes it back. */
export function Feedback({ turnId, targetId, stored, onRated }: { turnId: string; targetId: string; stored?: string | undefined; onRated?: (v: Verdict | null) => void }) {
  const [verdict, set] = useState(() => chosen(stored));
  const [note, type] = useState("");
  const [sent, setSent] = useState(false);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState("");

  async function send(next: Verdict | null, text?: string) {
    setBusy(true);
    setProblem("");
    try {
      await api.verdict({
        turn_id: turnId,
        verdict_target_id: targetId,
        verdict: next ?? "clear",
        ...(text === undefined ? {} : { note: text }),
      });
      set(next);
      onRated?.(next);
      setSent(text !== undefined);
    } catch (error) {
      setProblem(errorText(error));
    }
    setBusy(false);
  }
  const button = (v: Verdict, label: string, Icon: typeof Check) => (
    <button
      type="button"
      className={verdict === v ? "primary" : "btn"}
      aria-pressed={verdict === v}
      disabled={busy}
      onClick={() => {
        void send(verdict === v ? null : v);
      }}
    >
      <Icon size={14} aria-hidden="true" />
      {label}
    </button>
  );
  return (
    <div className="noprint space-y-3 border-t border-border pt-3">
      <div className="wrap" role="group" aria-label="Rate this answer">
        <span className="sub mr-1">Is this answer right?</span>
        {button("correct", "Correct", Check)}
        {button("wrong", "Wrong", X)}
      </div>
      <p role="status" className="sub">
        {problem ||
          (verdict === null
            ? "Not rated yet."
            : verdict === "correct"
              ? "Marked as correct. Thank you."
              : sent
                ? "Marked as wrong. Your note is saved."
                : "Marked as wrong. Thank you.")}
      </p>
      {verdict === "wrong" && !sent && (
        <form
          className="flex flex-col gap-2 sm:flex-row"
          onSubmit={(e) => {
            e.preventDefault();
            void send("wrong", note.trim());
          }}
        >
          <input
            className="field"
            aria-label="What is wrong? (optional)"
            placeholder="What is wrong? (optional)"
            maxLength={500}
            value={note}
            onChange={(e) => {
              type(e.target.value);
            }}
          />
          <button className="btn shrink-0" disabled={busy || !note.trim()}>
            Send note
          </button>
        </form>
      )}
    </div>
  );
}
