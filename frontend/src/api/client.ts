/**
 * The only way screens call the backend: a typed client generated from
 * docs/contracts/openapi.yaml (`npm run api:types`). Requests go to `/api`, which the
 * Vite dev server proxies to the FastAPI backend (or MSW answers in mock mode).
 */
import createClient from "openapi-fetch";
import { useAuth, whenSignedIn } from "../state/auth";
import type { components, paths } from "./schema";

export type Schemas = components["schemas"];

/** 401 codes that mean "your token no longer works": sign in again in the modal. */
const SESSION_ENDED = new Set(["session_expired", "invalid_token", "not_signed_in"]);
/** Sign-in calls answer 401 for a wrong password; that is not an ended session. */
const SIGN_IN_PATHS = ["/auth/login", "/auth/logout", "/auth/invites/accept"];

function withToken(request: Request, token: string | null): Request {
  if (token !== null) request.headers.set("Authorization", `Bearer ${token}`);
  return request;
}

async function errorCode(response: Response): Promise<string | null> {
  try {
    const body: unknown = await response.json();
    const error = isRecord(body) && isRecord(body.error) ? body.error : null;
    return error !== null && typeof error.code === "string" ? error.code : null;
  } catch {
    return null;
  }
}

/**
 * Every request: send the token (B1.7). If the token has stopped working, the sign-in
 * modal opens and the request waits; after signing in it is sent again, so the user
 * stays where they were. With no token at all, a 401 sends the app to the sign-in page.
 */
async function send(request: Request): Promise<Response> {
  const path = new URL(request.url).pathname;
  // Look fetch up on every call, so test and mock interceptors are always used.
  if (SIGN_IN_PATHS.some((p) => path.endsWith(p))) {
    return globalThis.fetch(withToken(request, useAuth.getState().token));
  }
  let { token } = useAuth.getState();
  // While the "sign in again" modal is open, wait for it instead of failing.
  if (token === null && useAuth.getState().expired) token = await whenSignedIn();
  const retry = request.clone();
  const response = await globalThis.fetch(withToken(request, token));
  if (response.status !== 401) return response;

  const code = await errorCode(response.clone());
  if (token !== null && code !== null && SESSION_ENDED.has(code)) {
    const fresh = await useAuth.getState().expire(token);
    return fresh === null ? response : globalThis.fetch(withToken(retry, fresh));
  }
  if (token === null && code === "not_signed_in") useAuth.getState().requireSignIn();
  return response;
}

export const api = createClient<paths>({
  baseUrl: `${window.location.origin}/api`,
  fetch: send,
});

/** A failed request in our standard error format (api/errors.py), or a network failure. */
export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly details: Record<string, unknown> | null;

  constructor(status: number, code: string, message: string, details: Record<string, unknown> | null) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.details = details;
  }

  /** No answer at all: offline, the server is down, or the request was blocked. */
  get isNetwork(): boolean {
    return this.status === 0;
  }
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

export function toApiError(status: number, body: unknown): ApiError {
  const error = isRecord(body) && isRecord(body.error) ? body.error : null;
  const code = error !== null && typeof error.code === "string" ? error.code : "http_error";
  const message =
    error !== null && typeof error.message === "string" ? error.message : "Something went wrong.";
  const details = error !== null && isRecord(error.details) ? error.details : null;
  return new ApiError(status, code, message, details);
}

type FetchResult<T> = { data?: T; error?: unknown; response: Response };

/** Await an openapi-fetch call: its data, or an ApiError. */
export async function unwrap<T>(call: Promise<FetchResult<T>>): Promise<T> {
  let result: FetchResult<T>;
  try {
    result = await call;
  } catch {
    throw new ApiError(0, "network", "We couldn't reach the server.", null);
  }
  if (result.error !== undefined || !result.response.ok || result.data === undefined) {
    throw toApiError(result.response.status, result.error);
  }
  return result.data;
}
