import { delay, http, HttpResponse } from "msw";
import type { Schemas } from "../api/client";
import { answerTo, clarified } from "./answers";

const slow = import.meta.env.MODE === "mocks" ? 900 : 0;

export const askHandlers = [
  http.post("/api/ask", async ({ request }) => {
    const { question, session_id } = (await request.json()) as Schemas["AskBody"];
    await delay(slow);
    if (/server is down/i.test(question)) return HttpResponse.json({ detail: "internal_error" }, { status: 500 });
    return HttpResponse.json({ ...answerTo(question), conversation_id: session_id ?? null });
  }),
  http.post("/api/clarify", async ({ request }) => {
    const body = (await request.json()) as Schemas["ClarifyBody"];
    await delay(slow);
    const labels = ["Net sales", "Gross sales", "Units sold"];
    return HttpResponse.json(clarified(body.free_text ?? labels[body.option_index ?? 0] ?? ""));
  }),
  http.post("/api/verdict", () => HttpResponse.json({ ok: true })),
];
