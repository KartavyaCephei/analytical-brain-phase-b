import { create } from "zustand";
import type { Schemas } from "../api/client";

/**
 * Who is signed in (B1.7). The access token lives in memory and in sessionStorage, so it
 * survives a reload but is not shared with other browser sessions. It is never put in
 * localStorage, the address bar or logs. The signed-in user's details (GET /me) are
 * cached by React Query under `meKey` (api/auth.ts).
 *
 * When the token stops working, `expired` opens the sign-in modal; requests made while it
 * is open wait for `whenSignedIn()` and are then sent again with the new token.
 */

const TOKEN_KEY = "onboarding.access_token";

function readStoredToken(): string | null {
  try {
    return window.sessionStorage.getItem(TOKEN_KEY);
  } catch {
    return null; // storage blocked by the browser: keep the token in memory only
  }
}

function storeToken(token: string | null): void {
  try {
    if (token === null) window.sessionStorage.removeItem(TOKEN_KEY);
    else window.sessionStorage.setItem(TOKEN_KEY, token);
  } catch {
    // storage blocked: the token stays in memory only
  }
}

type AuthState = {
  token: string | null;
  /** The token stopped working: the "sign in again" modal is open. */
  expired: boolean;
  /** A request said nobody is signed in: the app goes to the sign-in page. */
  signInRequired: boolean;
  /** An invite token read from /invite/<token>, held in memory only. */
  inviteToken: string | null;
  signIn: (response: Schemas["LoginResponse"]) => void;
  signOut: () => void;
  /** The server refused `tokenUsed`; resolves with the new token after signing in again. */
  expire: (tokenUsed: string) => Promise<string | null>;
  requireSignIn: () => void;
  clearSignInRequired: () => void;
  setInviteToken: (token: string | null) => void;
};

/** Requests waiting for the user to sign in again (null: they signed out instead). */
let waiting: ((token: string | null) => void)[] = [];

function release(token: string | null): void {
  const list = waiting;
  waiting = [];
  for (const resolve of list) resolve(token);
}

export const useAuth = create<AuthState>()((set, get) => ({
  token: readStoredToken(),
  expired: false,
  signInRequired: false,
  inviteToken: null,
  signIn: (response) => {
    storeToken(response.access_token);
    set({ token: response.access_token, expired: false, signInRequired: false });
    release(response.access_token);
  },
  signOut: () => {
    storeToken(null);
    set({ token: null, expired: false, signInRequired: false });
    release(null);
  },
  expire: (tokenUsed) => {
    const { token } = get();
    // Someone already signed in again with a newer token: use that one.
    if (token !== null && token !== tokenUsed) return Promise.resolve(token);
    if (token !== null) {
      storeToken(null);
      set({ token: null, expired: true });
    }
    return whenSignedIn();
  },
  requireSignIn: () => {
    set({ signInRequired: true });
  },
  clearSignInRequired: () => {
    set({ signInRequired: false });
  },
  setInviteToken: (token) => {
    set({ inviteToken: token });
  },
}));

/** Resolves with the new token once the user signs in again, or null if they sign out. */
export function whenSignedIn(): Promise<string | null> {
  return new Promise((resolve) => {
    waiting.push(resolve);
  });
}

/** Tests: forget everything (and release anything still waiting). */
export function resetAuth(): void {
  storeToken(null);
  release(null);
  useAuth.setState({ token: null, expired: false, signInRequired: false, inviteToken: null });
}
