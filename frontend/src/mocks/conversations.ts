/** The mock server of old chats and evidence (steps 12 and 14). What is asked in this page is kept until a reload. */
import { http, HttpResponse } from "msw";
import type { Schemas } from "../api/client";
import { cases, november } from "./answers";
import { evidence } from "./evidence";
import { conversations } from "./history";
import { euro, reply, type Reply } from "./make";

type Item = Schemas["ConversationItem"];
type Turn = Schemas["ConversationTurn"];
type Chat = { item: Item; turns: Turn[] };
const PAGE = 10;
const LIST = 20;

const turn = (seq: number, question: string, response: Reply | null, more: Partial<Turn> = {}): Turn => ({
  seq,
  turn_id: response?.turn_id ?? "T-hidden-" + String(seq),
  question,
  asked_at_text: `22 December 2026, 10:${String(seq).padStart(2, "0")}`,
  state: response ? "shown" : "hidden",
  response,
  ...more,
});

function start(): Chat[] {
  const [first, second, third] = conversations.items ?? [];
  if (!first || !second || !third) return [];
  const long = Array.from({ length: 25 }, (_, i) =>
    turn(i + 1, `Question ${String(i + 1)}`, reply([november({ headline: `Answer ${String(i + 1)}: ${euro(1000 * (i + 1))}`, charts: [] })])),
  );
  const rated = reply([november()]);
  const target = rated.answers[0]?.verdict_target_id ?? "";
  const back = cases[0]?.turns[0]?.reply();
  if (back?.answers[0]) back.answers[0].clarify_expires_at = "2026-12-19T10:30:00Z";
  return [
    { item: { ...first, question_count: 25 }, turns: long },
    {
      item: { ...second, question_count: 3 },
      turns: [turn(1, second.title, rated, { verdicts: { [target]: "correct" } }), turn(2, "Show margin by store", null), turn(3, "Show sales for North last month", back ?? null)],
    },
    { item: third, turns: [turn(1, third.title, reply([november()]))] },
    ...Array.from({ length: 20 }, (_, i): Chat => {
      const title = `Orders in week ${String(i + 1)}`;
      return { item: { conversation_id: "old-" + String(i + 1), title, date_text: "Nov 30", question_count: 1, kind_label: "Result", saved: false }, turns: [turn(1, title, reply([november()]))] };
    }),
  ];
}
let chats = start();
export function forgetConversations() {
  chats = start();
}

export function keepTurn(id: string | null | undefined, question: string, response: Reply) {
  if (!id) return;
  let chat = chats.find((c) => c.item.conversation_id === id);
  if (!chat) chat = { item: { conversation_id: id, title: question, date_text: "Today", question_count: 0, kind_label: "Result", saved: false }, turns: [] };
  chat.turns.push(turn(chat.turns.length + 1, question, response, { asked_at_text: "Today" }));
  chat.item.question_count = chat.turns.length;
  chats = [chat, ...chats.filter((c) => c !== chat)];
}

const missing = () => HttpResponse.json({ detail: "not_found" }, { status: 404 });
const find = (id: unknown) => chats.find((c) => c.item.conversation_id === id);

export const conversationHandlers = [
  http.get("/api/conversations", ({ request }) => {
    const search = new URL(request.url).searchParams;
    const q = (search.get("q") ?? "").toLowerCase();
    const from = Number(search.get("cursor") ?? 0);
    const hits = chats.filter((c) => (search.get("saved") !== "true" || c.item.saved) && c.turns.some((t) => t.question.toLowerCase().includes(q)));
    return HttpResponse.json({ items: hits.slice(from, from + LIST).map((c) => c.item), next_cursor: hits.length > from + LIST ? String(from + LIST) : null });
  }),
  http.get("/api/conversations/:id/turns", ({ params, request }) => {
    const chat = find(params.id);
    if (!chat) return missing();
    const before = Number(new URL(request.url).searchParams.get("before_seq") ?? Infinity);
    const older = chat.turns.filter((t) => t.seq < before);
    const page = older.slice(-PAGE);
    return HttpResponse.json({
      conversation_id: chat.item.conversation_id,
      saved: chat.item.saved,
      turns: page,
      older_before_seq: older.length > page.length ? page[0]?.seq : null,
    });
  }),
  http.put("/api/conversations/:id/saved", async ({ params, request }) => {
    const chat = find(params.id);
    if (!chat) return missing();
    const { saved } = (await request.json()) as Schemas["Saved"];
    chat.item = { ...chat.item, saved };
    return HttpResponse.json({ saved });
  }),
  http.get("/api/turns/:id/evidence", ({ params }) => {
    const found = chats.flatMap((c) => c.turns).find((t) => t.turn_id === params.id);
    if (!found) return missing();
    const head = { turn_id: found.turn_id, question: found.question, state: found.state };
    return HttpResponse.json(found.state === "hidden" ? head : { ...evidence, ...head });
  }),
];
