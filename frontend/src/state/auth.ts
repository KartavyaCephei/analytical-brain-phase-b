import { create } from "zustand";

/**
 * The access token lives in memory and in sessionStorage, so it survives a reload but is not shared with other browser
 * sessions (UI-7). It is never put in localStorage, the address bar or logs. When the server refuses it, `needed` opens
 * the screen "Paste your access token"; requests made while it is open wait and are then sent again.
 */
const TOKEN_KEY = "cephei.access_token";

function readStored(): string | null {
  try {
    return window.sessionStorage.getItem(TOKEN_KEY);
  } catch {
    return null; // storage blocked by the browser: the token stays in memory only
  }
}

function store(token: string | null): void {
  try {
    if (token === null) window.sessionStorage.removeItem(TOKEN_KEY);
    else window.sessionStorage.setItem(TOKEN_KEY, token);
  } catch {
    // storage blocked: the token stays in memory only
  }
}

/**
 * Who a token belongs to: tenant and user, or null when it cannot be read. Nothing is checked here and no right
 * comes from it. It only tells whether the next token is of the same person.
 */
function ownerOf(token: string): string | null {
  try {
    const part = (token.split(".")[1] ?? "").replace(/-/g, "+").replace(/_/g, "/");
    const bytes = Uint8Array.from(atob(part), (c) => c.charCodeAt(0));
    const claims = JSON.parse(new TextDecoder().decode(bytes)) as Record<string, unknown> | null;
    const { tenant_id: tenant, sub: user } = claims ?? {};
    return typeof tenant === "string" && typeof user === "string" && tenant && user ? JSON.stringify([tenant, user]) : null;
  } catch {
    return null;
  }
}

type AuthState = {
  token: string | null;
  needed: boolean;
  /** A token was sent and refused (not: there was none). */
  refused: boolean;
  /** Goes up when the token is of another user, or when that is not known. Then everything that is loaded is dropped. */
  session: number;
  setToken: (token: string) => void;
  /** The server answered 401 to `used`; resolves with a newer token. */
  renew: (used: string | null) => Promise<string>;
};

/** The last token that was used; also after the server has refused it. */
let last = readStored();
let waiting: { go: (token: string) => void; stop: () => void }[] = [];

export const useAuth = create<AuthState>()((set, get) => ({
  token: readStored(),
  needed: false,
  refused: false,
  session: 0,
  setToken: (token) => {
    const owner = ownerOf(token);
    const same = last === null || (owner !== null && owner === ownerOf(last));
    last = token;
    store(token);
    set({ token, needed: false, refused: false, session: get().session + (same ? 0 : 1) });
    const list = waiting;
    waiting = [];
    // The question of one user is never sent as another one.
    for (const w of list) {
      if (same) w.go(token);
      else w.stop();
    }
  },
  renew: (used) => {
    const { token } = get();
    if (token !== null && token !== used) return Promise.resolve(token);
    store(null);
    set({ token: null, needed: true, refused: used !== null || get().refused });
    return new Promise((go, stop) => {
      waiting.push({
        go,
        stop: () => {
          stop(new Error("session_changed"));
        },
      });
    });
  },
}));

/** Tests: forget everything. */
export function resetAuth(token: string | null = null): void {
  waiting = [];
  last = token;
  store(token);
  useAuth.setState({ token, needed: false, refused: false });
}
