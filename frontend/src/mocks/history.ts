/** Made-up conversations (step 14). */
import type { Schemas } from "../api/client";

const item = (
  conversation_id: string,
  title: string,
  more: Partial<Schemas["ConversationItem"]> = {},
): Schemas["ConversationItem"] => ({
  conversation_id,
  title,
  date_text: "Dec 22",
  question_count: 1,
  kind_label: "Result",
  saved: false,
  ...more,
});

export const conversations: Schemas["ConversationList"] = {
  items: [
    item("c-1", "What were net sales by region in November?", {
      question_count: 3,
      scope_line: "All regions · Net sales",
      value_text: "€412,000",
      spark: [362000, 381000, 395000, 412000],
    }),
    item("c-2", "How many orders did the North region have?", {
      date_text: "Dec 19",
      saved: true,
      scope_line: "North · Orders",
      value_text: "1,240",
      spark: [1310, 1275, 1260, 1240],
    }),
    item("c-3", "Which product range sold the most in the South region?", { date_text: "Dec 15", kind_label: "Ranking" }),
  ],
};
