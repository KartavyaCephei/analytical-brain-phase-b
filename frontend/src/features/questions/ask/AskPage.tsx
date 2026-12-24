import { ArrowUpRight } from "lucide-react";
import type { Schemas } from "../../../api/client";
import { go } from "../shell/route";
import { ask } from "./chats";
import { Composer } from "./Composer";

/** The first page. A part without its value in `/me` is not shown (ASK-101). */
export function AskPage({ me }: { me: Schemas["MeReply"] }) {
  const start = (question: string) => {
    const id = crypto.randomUUID();
    void ask(id, question);
    go("chat", id);
  };
  const place = [me.area_label, me.client_name].filter(Boolean).join(" · ");
  const examples = (me.examples ?? []).slice(0, 3);
  return (
    <div className="mx-auto max-w-[820px] pt-[6vh]">
      <div className="mb-7">
        {place && <span className="cap">{place}</span>}
        <h1 className="mt-3">What would you like to know?</h1>
      </div>
      <Composer send={start} />
      {me.data_as_of_text && <p className="sub mt-3 text-right">{me.data_as_of_text}</p>}
      {examples.length > 0 && (
        <div className="mt-9 grid gap-3 sm:grid-cols-3" role="group" aria-label="Example questions">
          {examples.map((e) => (
            <button
              key={e.question}
              type="button"
              className="box flex items-start justify-between gap-3 text-left hover:border-brand"
              onClick={() => {
                start(e.question);
              }}
            >
              <span className="text-[15px] leading-6 font-medium">{e.question}</span>
              <ArrowUpRight size={16} aria-hidden="true" className="mt-1" />
            </button>
          ))}
        </div>
      )}
    </div>
  );
}
