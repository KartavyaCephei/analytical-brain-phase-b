/** The conversations of the user (step 14): the page, or `compact` in a drawer. Search and filter run on the server. */
import { ArrowRight, Bookmark, Plus, Search } from "lucide-react";
import type { Schemas } from "../../../api/client";
import { Seg } from "../shell/controls";

type Item = Schemas["ConversationItem"];
type Props = {
  list?: Schemas["ConversationList"] | null | undefined;
  search: string;
  setSearch: (text: string) => void;
  savedOnly: boolean;
  setSavedOnly: (on: boolean) => void;
  open: (conversationId: string) => void;
  toggleSaved: (item: Item) => void;
  newQuestion: () => void;
  loadMore: (cursor: string) => void;
  compact?: boolean;
  openAll?: () => void;
};

/** A small line without axes. The raw values give only the position of the points (UI-3). */
function Spark({ values }: { values: number[] }) {
  if (values.length < 2) return null;
  const low = Math.min(...values);
  const high = Math.max(...values);
  const points = values
    .map((v, i) => `${String((100 * i) / (values.length - 1))},${String(high === low ? 24 : 46 - (44 * (v - low)) / (high - low))}`)
    .join(" ");
  return (
    <svg aria-hidden="true" viewBox="0 0 100 48" preserveAspectRatio="none" className="h-12 w-32">
      <polyline points={points} fill="none" stroke="var(--color-series-1)" strokeWidth="2" vectorEffect="non-scaling-stroke" />
    </svg>
  );
}

export function Conversations(p: Props) {
  const items = p.list?.items ?? [];
  const cursor = p.list?.next_cursor;
  return (
    <div className={p.compact ? "min-w-0" : "mx-auto w-full max-w-4xl min-w-0"}>
      {!p.compact && (
        <div className="split mb-7">
          <h1>Conversations</h1>
          <button type="button" className="primary" onClick={p.newQuestion}>
            <Plus size={15} aria-hidden="true" />
            New question
          </button>
        </div>
      )}
      <div className="split mb-7">
        <label className="field row min-w-0 flex-1">
          <Search size={15} aria-hidden="true" />
          <input
            data-start={p.compact ? "" : undefined}
            aria-label="Search conversations"
            placeholder="Search any question"
            className="w-full"
            maxLength={200}
            value={p.search}
            onChange={(e) => {
              p.setSearch(e.target.value);
            }}
          />
        </label>
        {!p.compact && (
          <Seg
            label="Show"
            options={["All", "Saved"]}
            value={p.savedOnly ? 1 : 0}
            set={(i) => {
              p.setSavedOnly(i === 1);
            }}
          />
        )}
      </div>
      {!p.list && (
        <p role="status" className="sub py-6">
          Loading conversations…
        </p>
      )}
      {items.map((t) => (
        <div key={t.conversation_id} className="rule row animate-rise py-4 hover:bg-subtle">
          <button
            type="button"
            className="row min-w-0 flex-1 gap-5 text-left"
            onClick={() => {
              p.open(t.conversation_id);
            }}
          >
            <span className="block min-w-0 flex-1">
              <span className="sub block">
                {t.date_text} · {t.question_count} {t.question_count === 1 ? "question" : "questions"} · {t.kind_label}
              </span>
              <span className="mt-1 block truncate text-base font-semibold">{t.title}</span>
              {(t.scope_line ?? t.value_text) && (
                <span className="sub mt-2 block truncate">{[t.scope_line, t.value_text].filter(Boolean).join(" · ")}</span>
              )}
            </span>
            {!p.compact && t.spark && (
              <span className="hidden sm:block">
                <Spark values={t.spark} />
              </span>
            )}
          </button>
          <button
            type="button"
            className="icon"
            title="Save conversation"
            aria-label={"Save conversation: " + t.title}
            aria-pressed={t.saved}
            onClick={() => {
              p.toggleSaved(t);
            }}
          >
            <Bookmark size={16} aria-hidden="true" fill={t.saved ? "currentColor" : "none"} />
          </button>
        </div>
      ))}
      {p.list && items.length === 0 && <p className="sub py-6">No matching conversations.</p>}
      {cursor && (
        <button
          type="button"
          className="btn mt-4"
          onClick={() => {
            p.loadMore(cursor);
          }}
        >
          Show more
        </button>
      )}
      {p.compact && p.openAll && (
        <button type="button" className="link mt-6" onClick={p.openAll}>
          Open full history <ArrowRight size={16} aria-hidden="true" />
        </button>
      )}
    </div>
  );
}
