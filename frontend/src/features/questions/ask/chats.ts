import { create } from "zustand";
import { api, ApiError, type Schemas, type StreamLine } from "../../../api/client";

/** The open conversations of this page, in memory only (UI-7). Step 14 loads old ones from the server. */
export type ChatTurn = {
  key: string;
  question: string;
  /** An old answer that this user may not see any more; there is no `response` then (step 14). */
  hidden?: boolean;
  /** The progress of the answer so far (step 13). */
  lines?: StreamLine[];
  /** None of the three: the answer is on its way. */
  response?: Schemas["TurnResponse"];
  error?: ApiError;
  /** This turn answers a question back; "Try again" sends the same reply again. */
  clarify?: Schemas["ClarifyBody"];
  /** The choice in the question back of this turn is made or has expired. */
  answered?: boolean;
};
type Chats = Record<string, ChatTurn[]>;

export const useChats = create<{ chats: Chats }>()(() => ({ chats: {} }));

function change(id: string, edit: (turns: ChatTurn[]) => ChatTurn[]) {
  useChats.setState(({ chats }) => ({ chats: { ...chats, [id]: edit(chats[id] ?? []) } }));
}
function patch(id: string, key: string, part: Partial<ChatTurn>) {
  change(id, (turns) => turns.map((t) => (t.key === key ? { ...t, ...part } : t)));
}

async function send(id: string, turn: ChatTurn) {
  const lines: StreamLine[] = [];
  const show = (line: StreamLine) => {
    lines.push(line);
    patch(id, turn.key, { lines: [...lines] });
  };
  try {
    const response = await (turn.clarify ? api.clarify(turn.clarify, show) : api.ask({ question: turn.question, session_id: id }, show));
    patch(id, turn.key, { response });
  } catch (error) {
    patch(id, turn.key, { error: error instanceof ApiError ? error : new ApiError(0, "internal_error") });
  }
}

export function openChat(id: string, turns: ChatTurn[]) {
  change(id, () => turns);
}

/** Ask in conversation `id`. A new chat has a new id made by the browser (ASK-102). */
export function ask(id: string, question: string) {
  const turn: ChatTurn = { key: crypto.randomUUID(), question };
  change(id, (turns) => [...turns, turn]);
  return send(id, turn);
}

export type ClarifyReply = { index: number; label: string } | { text: string };

/** Answer the question back of turn `key`: its buttons close, and the reply is the next turn (ASK-112). */
export function answerClarify(id: string, key: string, stateId: string, reply: ClarifyReply) {
  const turn: ChatTurn = {
    key: crypto.randomUUID(),
    question: "label" in reply ? reply.label : reply.text,
    clarify: {
      clarify_state_id: stateId,
      session_id: id,
      ...("label" in reply ? { option_index: reply.index } : { free_text: reply.text }),
    },
  };
  patch(id, key, { answered: true });
  change(id, (turns) => [...turns, turn]);
  return send(id, turn);
}

/** Case 5: the same question again, in the place of the failed answer. */
export function retry(id: string, key: string) {
  const failed = useChats.getState().chats[id]?.find((t) => t.key === key);
  if (failed === undefined) return Promise.resolve();
  const turn: ChatTurn = { key, question: failed.question, ...(failed.clarify ? { clarify: failed.clarify } : {}) };
  change(id, (turns) => turns.map((t) => (t.key === key ? turn : t)));
  return send(id, turn);
}
