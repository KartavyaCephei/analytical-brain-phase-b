/** The mock server: one registered file for each area. */
import { http, HttpResponse } from "msw";
import { askHandlers } from "./ask";
import { boardHandlers } from "./boards";
import { conversationHandlers } from "./conversations";
import { homeHandlers } from "./home";
import { me } from "./me";
import { viewHandlers } from "./views";
import { watchHandlers } from "./watch";

export const handlers = [
  http.get("/api/me", ({ request }) =>
    request.headers.has("Authorization") ? HttpResponse.json(me) : HttpResponse.json({ detail: "unauthorized" }, { status: 401 }),
  ),
  ...askHandlers,
  ...conversationHandlers,
  ...homeHandlers,
  ...viewHandlers,
  ...boardHandlers,
  ...watchHandlers,
];
