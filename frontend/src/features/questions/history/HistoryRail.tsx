import { ArrowRight, Bookmark, MessagesSquare, Search } from "lucide-react";
import type { Schemas } from "../../../api/client";

type Props = {
  items?: Schemas["ConversationItem"][] | null | undefined;
  current?: string | undefined;
  open: (conversationId: string) => void;
  /** Opens the drawer with the search. */
  find: () => void;
  openAll: () => void;
};

/** The list beside a chat (step 14). Nothing until the list has arrived. */
export function HistoryRail({ items, current, open, find, openAll }: Props) {
  if (!items) return null;
  return (
    <nav
      aria-label="Chat history"
      className="noprint hidden max-h-[calc(100dvh-160px)] self-start overflow-auto border-r border-border pr-5 lg:sticky lg:top-36 lg:block"
    >
      <div className="split mb-3">
        <h3>History</h3>
        <button type="button" className="icon" title="Find conversation" aria-label="Find conversation" onClick={find}>
          <Search size={16} aria-hidden="true" />
        </button>
      </div>
      {items.length === 0 && <p className="sub">No conversations yet.</p>}
      {items.map((t) => (
        <button
          key={t.conversation_id}
          type="button"
          aria-current={current === t.conversation_id ? "page" : undefined}
          className={
            "mb-1 flex w-full items-start gap-2 rounded-xl px-3 py-3 text-left text-[13px] leading-5 hover:bg-subtle " +
            (current === t.conversation_id ? "bg-brand-soft text-brand" : "text-muted")
          }
          onClick={() => {
            if (current !== t.conversation_id) open(t.conversation_id);
          }}
        >
          {t.saved ? (
            <Bookmark size={15} aria-label="Saved" className="mt-0.5" />
          ) : (
            <MessagesSquare size={15} aria-hidden="true" className="mt-0.5" />
          )}
          <span className="line-clamp-2 wrap-anywhere">{t.title}</span>
        </button>
      ))}
      <button type="button" className="link mt-4" onClick={openAll}>
        All conversations <ArrowRight size={14} aria-hidden="true" />
      </button>
    </nav>
  );
}
