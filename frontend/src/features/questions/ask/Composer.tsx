import { useState } from "react";
import { ArrowUp, CornerDownRight, Layers } from "lucide-react";

/** Enter sends, Shift+Enter makes a new line (ASK-102). `scope`: what the follow-up goes on with (ASK-103). */
export function Composer({ send, scope, follow = false }: { send: (q: string) => void; scope?: string[]; follow?: boolean }) {
  const [text, type] = useState("");
  return (
    <form
      className="rounded-2xl border border-border-strong bg-surface p-3 shadow-card focus-within:border-muted"
      onSubmit={(e) => {
        e.preventDefault();
        if (!text.trim()) return;
        send(text.trim());
        type("");
      }}
    >
      <div className="row gap-3">
        <Layers size={18} className="ml-1" aria-hidden="true" />
        <textarea
          rows={1}
          value={text}
          onChange={(e) => {
            type(e.target.value);
          }}
          aria-label="Your question"
          className="max-h-32 min-w-0 flex-1 resize-none text-[15px] leading-6 [field-sizing:content]"
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
              e.preventDefault();
              e.currentTarget.form?.requestSubmit();
            }
          }}
          placeholder={follow ? "Ask a follow-up…" : "Ask a question about your business…"}
        />
        <button className="primary size-9 rounded-xl p-0" aria-label="Send question" disabled={!text.trim()}>
          <ArrowUp size={18} />
        </button>
      </div>
      {scope && scope.length > 0 && (
        <p className="wrap pt-2 pl-1 text-xs text-muted">
          <CornerDownRight size={13} aria-hidden="true" />
          {["In context", ...scope].join(" · ")}
        </p>
      )}
    </form>
  );
}
