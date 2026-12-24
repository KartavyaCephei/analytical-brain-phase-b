/**
 * The only way screens call the server (BLD-7). Types come from docs/contracts/ui-openapi.json (`npm run api:types`).
 * Requests go to `/api`. Every error body is {"detail": code} (spec block EF 2.2).
 */
import { useAuth } from "../state/auth";
import type { components } from "./schema";
import type { BoardList } from "./later";

export type Schemas = components["schemas"];

/** A failed request. Code "network": no answer at all (offline, server down). */
export class ApiError extends Error {
  readonly status: number;
  readonly code: string;

  constructor(status: number, code: string) {
    super(code);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
  }
}

async function errorCode(response: Response): Promise<string> {
  try {
    const body: unknown = await response.json();
    if (typeof body === "object" && body !== null && "detail" in body && typeof body.detail === "string") return body.detail;
  } catch {
    // no JSON body
  }
  return "internal_error";
}

type Method = "GET" | "POST" | "PUT" | "DELETE";

/** A reply for the user before is thrown away (`session` of state/auth). */
function sameUser(session: number) {
  if (useAuth.getState().session !== session) throw new ApiError(0, "session_changed");
}

/** On 401 the token screen opens, the request waits for the new token and is sent again. */
async function call(method: Method, path: string, body?: unknown): Promise<Response> {
  const { session, needed, renew } = useAuth.getState();
  let { token } = useAuth.getState();
  const next = () =>
    renew(token).catch(() => {
      throw new ApiError(0, "session_changed");
    });
  if (needed) token = await next();
  for (;;) {
    let response: Response;
    try {
      response = await fetch(window.location.origin + "/api" + path, {
        method,
        headers: {
          ...(token === null ? {} : { Authorization: "Bearer " + token }),
          ...(body === undefined ? {} : { "Content-Type": "application/json" }),
        },
        ...(body === undefined ? {} : { body: JSON.stringify(body) }),
      });
    } catch {
      throw new ApiError(0, "network");
    }
    sameUser(session);
    if (response.status === 401) {
      token = await next();
      continue;
    }
    if (!response.ok) throw new ApiError(response.status, await errorCode(response));
    return response;
  }
}

async function request<T>(method: Method, path: string, body?: unknown): Promise<T> {
  const { session } = useAuth.getState();
  const response = await call(method, path, body);
  if (response.status === 204) return undefined as T;
  const reply: unknown = await response.json().catch(() => {
    throw new ApiError(response.status, "internal_error");
  });
  sameUser(session);
  return reply as T;
}

/** A line of the progress of a turn (step 13). */
export type StreamLine = Schemas[
  | "AcceptedLine"
  | "InterpretedLine"
  | "RecordsLine"
  | "ChartLine"
  | "CheckingLine"
  | "CheckedLine"
  | "DoneLine"
  | "ErrorLine"];

/**
 * One JSON object per line; `done` has the answer (PRG-6). A stream that ends without `done` or `error` is
 * "stream_broken". The question is never sent again from here: the server goes on with it and stores it (PRG-7).
 */
async function stream(path: string, body: unknown, onLine: (line: StreamLine) => void): Promise<Schemas["TurnResponse"]> {
  const { session } = useAuth.getState();
  const response = await call("POST", path, body);
  const broken = () => new ApiError(0, "stream_broken");
  if (!response.body) throw broken();
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let rest = "";
  for (;;) {
    const chunk = await reader.read().catch(() => {
      throw broken();
    });
    sameUser(session);
    rest += chunk.done ? decoder.decode() + "\n" : decoder.decode(chunk.value, { stream: true });
    const lines = rest.split("\n");
    rest = lines.pop() ?? "";
    for (const text of lines) {
      if (!text.trim()) continue;
      let line: StreamLine;
      try {
        line = JSON.parse(text) as StreamLine;
      } catch {
        throw broken();
      }
      if (line.type === "done") return line.response;
      if (line.type === "error") throw new ApiError(0, line.code);
      onLine(line);
    }
    if (chunk.done) throw broken();
  }
}

const chatPath = (id: string) => "/conversations/" + encodeURIComponent(id);
const boardPath = (id: string) => "/boards/" + encodeURIComponent(id);
function query(values: Record<string, string | undefined>): string {
  const text = new URLSearchParams(Object.entries(values).flatMap(([k, v]) => (v ? [[k, v]] : []))).toString();
  return text && "?" + text;
}

export const api = {
  me: () => request<Schemas["MeReply"]>("GET", "/me"),
  ask: (body: Schemas["AskBody"], onLine: (line: StreamLine) => void) => stream("/ask/stream", body, onLine),
  clarify: (body: Schemas["ClarifyBody"], onLine: (line: StreamLine) => void) => stream("/clarify/stream", body, onLine),
  evidence: (turnId: string) => request<Schemas["EvidenceReply"]>("GET", "/turns/" + encodeURIComponent(turnId) + "/evidence"),
  conversations: (find: { q?: string; saved?: boolean; cursor?: string }) =>
    request<Schemas["ConversationList"]>("GET", "/conversations" + query({ q: find.q, saved: find.saved ? "true" : "", cursor: find.cursor })),
  turns: (id: string, beforeSeq?: number) =>
    request<Schemas["ConversationTurns"]>("GET", chatPath(id) + "/turns" + query({ before_seq: beforeSeq?.toString() })),
  save: (id: string, saved: boolean) => request<Schemas["Saved"]>("PUT", chatPath(id) + "/saved", { saved }),
  // step 17
  home: (area: string) => request<Schemas["HomeReply"]>("GET", "/home" + query({ area })),
  // step 15
  createView: (body: Schemas["ViewCreate"]) => request<Schemas["ViewCreated"]>("POST", "/views", body),
  runView: (viewId: string, body: Schemas["ViewRun"]) => request<Schemas["BlockResult"]>("POST", "/views/" + encodeURIComponent(viewId) + "/run", body),
  extras: (turnId: string, cardId: string) =>
    request<Schemas["ExtrasReply"]>("GET", "/turns/" + encodeURIComponent(turnId) + "/cards/" + encodeURIComponent(cardId) + "/extras"),
  values: (area: string, dimension: string) => request<Schemas["ValuesReply"]>("GET", "/values" + query({ area, dimension })),
  // step 16
  boards: () => request<BoardList>("GET", "/boards"),
  board: (id: string) => request<Schemas["Board"]>("GET", boardPath(id)),
  createBoard: (body: Schemas["BoardCreate"]) => request<Schemas["Board"]>("POST", "/boards", body),
  saveBoard: (id: string, body: Schemas["BoardSave"]) => request<Schemas["Board"]>("PUT", boardPath(id), body),
  deleteBoard: (id: string) => request<undefined>("DELETE", boardPath(id)),
  pinBoard: (id: string, pinned: boolean) => request<Schemas["Pinned"]>("PUT", boardPath(id) + "/pin", { pinned }),
  startPage: (id: string | null) => request<Schemas["StartPage"]>("PUT", "/preferences/start-page", { board_id: id }),
  rules: () => request<Schemas["WatchRules"]>("GET", "/watch-rules"),
  createRule: (body: Schemas["WatchRuleBody"]) => request<Schemas["WatchRule"]>("POST", "/watch-rules", body),
  saveRule: (id: string, body: Schemas["WatchRuleBody"]) => request<Schemas["WatchRule"]>("PUT", "/watch-rules/" + encodeURIComponent(id), body),
  deleteRule: (id: string) => request<undefined>("DELETE", "/watch-rules/" + encodeURIComponent(id)),
  checkRules: () => request<Schemas["WatchCheck"]>("POST", "/watch-rules/check"),
  verdict: (body: Schemas["VerdictBody"]) => request<unknown>("POST", "/verdict", body),
};
