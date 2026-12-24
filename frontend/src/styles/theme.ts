import { create } from "zustand";

/** Light or dark (THM-2, THM-4). The choice is the only thing that the UI keeps in localStorage (UI-7). */
export type Theme = "light" | "dark";
const KEY = "cephei.theme";

function saved(): Theme {
  try {
    return localStorage.getItem(KEY) === "dark" ? "dark" : "light";
  } catch {
    return "light";
  }
}

function apply(theme: Theme) {
  document.documentElement.dataset.theme = theme;
}

export const useTheme = create<{ theme: Theme; setTheme: (theme: Theme) => void }>()((set) => ({
  theme: saved(),
  setTheme: (theme) => {
    apply(theme);
    try {
      localStorage.setItem(KEY, theme);
    } catch {
      // storage blocked: the choice holds until the page is closed
    }
    set({ theme });
  },
}));

export function startTheme() {
  apply(useTheme.getState().theme);
}

/** The value of a colour name of theme.css, for charts. */
export function colour(name: string): string {
  return getComputedStyle(document.documentElement).getPropertyValue("--color-" + name).trim();
}
export const SERIES = ["series-1", "series-2", "series-3", "series-4", "series-5", "series-6"] as const;
