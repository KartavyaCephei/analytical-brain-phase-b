/** The mock server: one registered file for each area. */
import { http, HttpResponse } from "msw";
import { askHandlers } from "./ask";
import { conversationHandlers } from "./conversations";
import { me } from "./me";

export const handlers = [
  http.get("/api/me", ({ request }) =>
    request.headers.has("Authorization") ? HttpResponse.json(me) : HttpResponse.json({ detail: "unauthorized" }, { status: 401 }),
  ),
  ...askHandlers,
  ...conversationHandlers,
];
