/**
 * The only way screens call the server (BLD-7). Types come from docs/contracts/ui-openapi.json (`npm run api:types`).
 * Requests go to `/api`. Every error body is {"detail": code} (spec block EF 2.2).
 */
import { useAuth } from "../state/auth";
import type { components } from "./schema";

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

/** On 401 the token screen opens, the request waits for the new token and is sent again. */
async function request<T>(method: "GET" | "POST", path: string, body?: unknown): Promise<T> {
  let { token } = useAuth.getState();
  if (useAuth.getState().needed) token = await useAuth.getState().renew(token);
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
    if (response.status === 401) {
      token = await useAuth.getState().renew(token);
      continue;
    }
    if (!response.ok) throw new ApiError(response.status, await errorCode(response));
    try {
      return (await response.json()) as T;
    } catch {
      throw new ApiError(response.status, "internal_error");
    }
  }
}

export const api = {
  me: () => request<Schemas["MeReply"]>("GET", "/me"),
  ask: (body: Schemas["AskBody"]) => request<Schemas["TurnResponse"]>("POST", "/ask", body),
  clarify: (body: Schemas["ClarifyBody"]) => request<Schemas["TurnResponse"]>("POST", "/clarify", body),
  verdict: (body: Schemas["VerdictBody"]) => request<unknown>("POST", "/verdict", body),
};
