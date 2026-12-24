import { ApiError } from "./client";

/** UI-6: an HTTP error carries only a code; the screen has one fixed sentence for each. */
const SENTENCES: Record<string, string> = {
  unauthorized: "Your access token is not accepted.",
  no_access: "You have no access to any data. Ask your administrator.",
  verdict_refused: "This answer can no longer be rated.",
  invalid_clarify_state: "This question can no longer be answered. Ask again.",
  not_found: "This was not found.",
  conflict: "This was changed in another window. Load the page again.",
  invalid_request: "The server did not accept this request.",
  not_pinnable: "This result cannot be pinned.",
  limit_reached: "The limit is reached.",
  server_misconfigured: "The service is not set up correctly. Tell your administrator.",
  no_published_model: "There is no published data model yet. Tell your administrator.",
  internal_error: "The server had an error.",
  stream_broken:
    "The connection was lost before the answer arrived. The server goes on with your question, so asking again can answer it twice.",
  network: "The server cannot be reached. Check your connection.",
};

export function errorText(error: unknown): string {
  const code = error instanceof ApiError ? error.code : "internal_error";
  return SENTENCES[code] ?? "The server had an error.";
}
