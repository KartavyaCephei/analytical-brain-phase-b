import { createContext, useContext, type ReactNode } from "react";

/** The tab's "Confirm all" button, shown by a panel next to its own Add button. */
export const TabActions = createContext<ReactNode>(null);

export function useTabActions(): ReactNode {
  return useContext(TabActions);
}
