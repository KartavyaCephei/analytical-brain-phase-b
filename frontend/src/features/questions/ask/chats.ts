import { go } from "../shell/route";
import { create } from "zustand";
import { useAuth } from "../../../state/auth";
import { api, ApiError, type Schemas, type StreamLine } from "../../../api/client";

/** The conversations opened in this page, in memory only (UI-7). Old ones come from the server (step 14). */
export type ChatTurn = {
  key: string;
  question: string;
  /** Of a stored turn: its number in the chat, its id, the date as text, the verdicts for each card. */
  seq?: number;
  turnId?: string;
  askedAt?: string;
  verdicts?: Record<string, string>;
  /** An old answer that this user may not see any more; there is no `response` then (CNV-9). */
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
/** `older`: there are older turns before this number. */
type Info = { saved: boolean; older?: number | null };

export const useChats = create<{ chats: Chats; info: Record<string, Info> }>()(() => ({ chats: {}, info: {} }));

/** Another user: nothing of the first one stays. */
useAuth.subscribe((now, before) => {
  if (now.session !== before.session) useChats.setState({ chats: {}, info: {} });
});

function change(id: string, edit: (turns: ChatTurn[]) => ChatTurn[]) {
  useChats.setState(({ chats }) => ({ chats: { ...chats, [id]: edit(chats[id] ?? []) } }));
}
/** Never makes a chat: it may have been cleared in the meantime. */
function patch(id: string, key: string, part: Partial<ChatTurn>) {
  if (useChats.getState().chats[id]) change(id, (turns) => turns.map((t) => (t.key === key ? { ...t, ...part } : t)));
}

async function send(id: string, turn: ChatTurn) {
  const lines: StreamLine[] = [];
  const show = (line: StreamLine) => {
    lines.push(line);
    const askedAt = line.type === "accepted" ? line.asked_at_text : null;
    patch(id, turn.key, { lines: [...lines], ...(askedAt ? { askedAt } : {}) });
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

export function setSaved(id: string, saved: boolean) {
  useChats.setState(({ info }) => ({ info: { ...info, [id]: { ...info[id], saved } } }));
}
function setOlder(id: string, older: number | null | undefined) {
  useChats.setState(({ info }) => ({ info: { ...info, [id]: { saved: info[id]?.saved ?? false, older: older ?? null } } }));
}

/** The stored JSON as it is (CNV-5). A question back that has a later turn is used (CNV-15). */
function stored(t: Schemas["ConversationTurn"], answered: boolean): ChatTurn {
  const response = t.response as Schemas["TurnResponse"] | null | undefined;
  return {
    key: t.turn_id,
    turnId: t.turn_id,
    seq: t.seq,
    question: t.question,
    askedAt: t.asked_at_text,
    verdicts: t.verdicts ?? {},
    answered,
    ...(t.state === "shown" && response ? { response } : { hidden: true }),
  };
}

/** The newest turns of a stored chat. A chat that was opened in the meantime stays as it is. */
export async function loadChat(id: string) {
  const page = await api.turns(id);
  if (useChats.getState().chats[id]) return;
  const turns = page.turns ?? [];
  setSaved(id, page.saved);
  setOlder(id, page.older_before_seq);
  openChat(id, turns.map((t, i) => stored(t, i < turns.length - 1)));
}

export const fetchOlder = (id: string, before: number) => api.turns(id, before);
export function addOlder(id: string, before: number, page: Schemas["ConversationTurns"]) {
  if (useChats.getState().info[id]?.older !== before) return; // this page is already there
  setOlder(id, page.older_before_seq);
  change(id, (turns) => [...(page.turns ?? []).map((t) => stored(t, true)), ...turns]);
}

/** After a lost connection: the stored answer of this turn, if the server has it (PRG-7). */
export async function look(id: string, key: string): Promise<boolean> {
  const turn = useChats.getState().chats[id]?.find((t) => t.key === key);
  const accepted = turn?.lines?.find((l) => l.type === "accepted");
  if (accepted?.type !== "accepted") return false;
  const page = await api.turns(id);
  const found = page.turns?.find((t) => t.turn_id === accepted.turn_id);
  if (!found) return false;
  change(id, (turns) => turns.map((t) => (t.key === key ? { ...stored(found, false), key } : t)));
  return true;
}

/** Keep the rating with the turn, so that it is still there when the chat is opened again. */
export function rated(id: string, key: string, target: string, verdict: string | null) {
  change(id, (turns) => turns.map((t) => (t.key === key ? { ...t, verdicts: { ...t.verdicts, [target]: verdict ?? "" } } : t)));
}

/** Ask in conversation `id`. A new chat has a new id made by the browser (ASK-102). */
export function ask(id: string, question: string) {
  const turn: ChatTurn = { key: crypto.randomUUID(), question };
  change(id, (turns) => [...turns, turn]);
  return send(id, turn);
}

/** Asks in a new chat and opens it. */
export function askNew(question: string) {
  const id = crypto.randomUUID();
  void ask(id, question);
  go("chat", id);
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
