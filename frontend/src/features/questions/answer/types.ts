import type { Schemas } from "../../../api/client";
import type { ClarifyReply } from "../ask/chats";

export type Card = Schemas["AnswerCard"];
/** What the reader can do from an answer. The transcript gives it. */
export type AnswerActions = {
  ask: (question: string) => void;
  retry: () => void;
  clarify: (stateId: string, reply: ClarifyReply) => void;
};
