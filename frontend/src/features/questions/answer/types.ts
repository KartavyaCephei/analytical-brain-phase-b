import type { Schemas } from "../../../api/client";
import type { ClarifyReply } from "../ask/chats";

export type Card = Schemas["AnswerCard"];
/** What the reader can do from an answer. The transcript gives it. */
export type AnswerActions = {
  ask: (question: string) => void;
  /** After a lost connection; false when the answer is not there yet. */
  look?: () => Promise<boolean>;
  rated?: (target: string, verdict: "correct" | "wrong" | null) => void;
  retry: () => void;
  clarify: (stateId: string, reply: ClarifyReply) => void;
};
