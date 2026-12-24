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

type AuthState = {
  token: string | null;
  needed: boolean;
  /** A token was sent and refused (not: there was none). */
  refused: boolean;
  setToken: (token: string) => void;
  /** The server answered 401 to `used`; resolves with a newer token. */
  renew: (used: string | null) => Promise<string>;
};

let waiting: ((token: string) => void)[] = [];

export const useAuth = create<AuthState>()((set, get) => ({
  token: readStored(),
  needed: false,
  refused: false,
  setToken: (token) => {
    store(token);
    set({ token, needed: false, refused: false });
    const list = waiting;
    waiting = [];
    for (const resolve of list) resolve(token);
  },
  renew: (used) => {
    const { token } = get();
    if (token !== null && token !== used) return Promise.resolve(token);
    store(null);
    set({ token: null, needed: true, refused: used !== null || get().refused });
    return new Promise((resolve) => {
      waiting.push(resolve);
    });
  },
}));

/** Tests: forget everything. */
export function resetAuth(token: string | null = null): void {
  waiting = [];
  store(token);
  useAuth.setState({ token, needed: false, refused: false });
}
