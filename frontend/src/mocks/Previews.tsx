/** Only in development: the 21 case screens and the pages that wait for their step (ASK-116). */
import { useEffect } from "react";
import { ArrowUpRight, Grid2X2 } from "lucide-react";
import { EmptyState } from "../components/EmptyState";
import { openChat, useChats } from "../features/questions/ask/chats";
import { Transcript } from "../features/questions/ask/Transcript";
import { cases } from "./answers";
import { BlocksCase } from "./BlocksCase";
import { pages } from "./pages";

/** A case is a real conversation with ready replies: the same components, and its buttons ask the mock server. */
function CaseChat({ id }: { id: string }) {
  const chat = "case-" + id;
  const turns = useChats((s) => s.chats[chat]);
  useEffect(() => {
    const entry = cases.find((c) => c.id === id);
    openChat(chat, (entry?.turns ?? []).map((t, i) => ({ key: chat + String(i), question: t.question, response: t.reply() })));
  }, [chat, id]);
  return turns ? <Transcript id={chat} turns={turns} fromTop /> : null;
}

export function PreviewScreen({ page, id }: { page: string; id: string }) {
  const entry = page === "case" ? cases.find((c) => c.id === id) : undefined;
  const other = page === "preview" ? pages.find((p) => p.id === id) : undefined;
  const title = entry?.title ?? other?.title;
  if (title === undefined) return <EmptyState icon={Grid2X2} message="This preview screen does not exist. Open Explore to choose one." />;
  return (
    <>
      <div className={"mx-auto mb-6 " + (other ? "max-w-[1240px]" : id === "blocks" ? "max-w-[1100px]" : "max-w-[850px]")}>
        <div className="cap mb-1">{entry ? `Preview case ${String(entry.no)} of ${String(cases.length)}` : "Preview with sample data"}</div>
        {/* The other pages have their own heading. */}
        {entry && (
          <p className="text-lg font-semibold" role="heading" aria-level={1}>
            {title}
          </p>
        )}
      </div>
      {other ? <div className="mx-auto max-w-[1240px]">{other.element}</div> : id === "blocks" ? <BlocksCase /> : <CaseChat id={id} />}
    </>
  );
}

export function PreviewList({ open }: { open: (page: string, id: string) => void }) {
  const group = (title: string, page: string, items: { id: string; title: string; no?: number }[]) => (
    <section aria-label={title} className="mt-6 first:mt-0">
      <h3 className="mb-3">{title}</h3>
      <div className="grid gap-3 sm:grid-cols-2">
        {items.map((x) => (
          <button key={x.id} type="button" className="row rounded-xl border border-border p-3 text-left hover:bg-subtle" onClick={() => { open(page, x.id); }}>
            {x.no !== undefined && (
              <span aria-hidden="true" className="w-5 shrink-0 text-muted">
                {x.no}
              </span>
            )}
            {x.title}
            <ArrowUpRight className="ml-auto" size={15} aria-hidden="true" />
          </button>
        ))}
      </div>
    </section>
  );
  return (
    <>
      {group("Answer states", "case", cases.filter((c) => c.no <= 13))}
      {group("New results", "case", cases.filter((c) => c.no > 13))}
      {group("Pages of later steps", "preview", pages)}
    </>
  );
}
