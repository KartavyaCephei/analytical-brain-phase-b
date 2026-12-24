import { http, HttpResponse } from "msw";
import type { Schemas } from "../api/client";
import { answerTo, clarified } from "./answers";
import { keepTurn } from "./conversations";
import type { Reply } from "./make";
import { ndjson } from "./stream";

const gap = import.meta.env.MODE === "mocks" ? 350 : 0;

/** The lines that the server sends for this reply; a phase without content is not sent (PRG-8). */
export function linesOf(response: Reply): object[] {
  const cards = response.answers.flatMap((a) => {
    const card = a.sub_question_id;
    const visual = a.charts?.[0];
    const rows = visual?.kind === "line" && visual.data?.columns.length === 2 ? visual.data.text?.slice(-4) : undefined;
    return [
      ...(a.scope_chips?.length ? [{ type: "interpreted", card, chips: a.scope_chips }] : []),
      ...(rows ? [{ type: "records", card, rows: rows.map(([label, value_text]) => ({ label, value_text })) }] : []),
      ...(visual ? [{ type: "chart", card, visual }, { type: "checking", card }, { type: "checked", card, passed: true, text: "The numbers were checked." }] : []),
    ];
  });
  return [{ type: "accepted", turn_id: response.turn_id, conversation_id: response.conversation_id }, ...cards, { type: "done", response }];
}

export const askHandlers = [
  http.post("/api/ask/stream", async ({ request }) => {
    const { question, session_id } = (await request.json()) as Schemas["AskBody"];
    if (/server is down/i.test(question)) return HttpResponse.json({ detail: "internal_error" }, { status: 500 });
    const response = { ...answerTo(question), conversation_id: session_id ?? null };
    keepTurn(session_id, question, response);
    const lines = linesOf(response);
    if (/connection breaks/i.test(question)) return ndjson(lines.slice(0, 2), { gap, broken: true });
    return ndjson(lines, { gap });
  }),
  http.post("/api/clarify/stream", async ({ request }) => {
    const body = (await request.json()) as Schemas["ClarifyBody"];
    const labels = ["Net sales", "Gross sales", "Units sold"];
    const said = body.free_text ?? labels[body.option_index ?? 0] ?? "";
    const response = clarified(said);
    keepTurn(body.session_id, said, response);
    return ndjson(linesOf(response), { gap });
  }),
  http.post("/api/verdict", () => HttpResponse.json({ ok: true })),
];
