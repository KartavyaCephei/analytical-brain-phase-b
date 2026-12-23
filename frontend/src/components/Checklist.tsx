import { Check, Circle, X } from "lucide-react";

export type CheckState = "ok" | "fail" | "skipped";
export type ChecklistItem = { key: string; label: string; state: CheckState };

const STATE = {
  ok: { Icon: Check, box: "bg-ok-bg text-ok", word: "passed" },
  fail: { Icon: X, box: "bg-err-bg text-err", word: "failed" },
  skipped: { Icon: Circle, box: "bg-subtle text-faint", word: "not checked" },
} as const;

/** The connection checklist: an icon and a word for every state (never colour alone). */
export function Checklist({ items, label }: { items: readonly ChecklistItem[]; label: string }) {
  return (
    <ul aria-label={label} className="flex flex-col gap-2.5">
      {items.map(({ key, label: text, state }) => {
        const { Icon, box, word } = STATE[state];
        return (
          <li key={key} className="flex items-center gap-3 text-sm">
            <span className={`inline-flex size-6 shrink-0 items-center justify-center rounded-full ${box}`}>
              <Icon aria-hidden="true" className="size-3.5" strokeWidth={2.25} />
            </span>
            <span className={state === "skipped" ? "text-muted" : "text-text"}>{text}</span>
            <span className="sr-only">({word})</span>
          </li>
        );
      })}
    </ul>
  );
}
