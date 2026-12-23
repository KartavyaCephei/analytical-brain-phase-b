import { create } from "zustand";

/**
 * What this browser session already knows that the API cannot give back yet: the
 * company name saved on Screen 1 (shown in the top bar). C8 has no "read company"
 * endpoint today; see the B1.4 report.
 */
type SessionState = {
  companyName: string | null;
  setCompanyName: (name: string) => void;
};

export const useSession = create<SessionState>()((set) => ({
  companyName: null,
  setCompanyName: (name) => {
    set({ companyName: name });
  },
}));
