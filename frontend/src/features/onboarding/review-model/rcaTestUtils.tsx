import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactNode } from "react";
import { ModelContext, type FullModelContext } from "./modelContext";

/** Render a Review 3 panel with its own query client and a model context (reviewer by default). */
export function renderWithModel(ui: ReactNode, context: Partial<FullModelContext> = {}) {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  const value: FullModelContext = {
    showTechnical: false,
    canEditMetrics: true,
    canEditRules: true,
    canReview: true,
    notAvailable: () => undefined,
    cardFor: () => undefined,
    stateOf: (item) => item.review_state,
    canActOn: () => false,
    act: () => undefined,
    ...context,
  };
  const user = userEvent.setup();
  render(
    <QueryClientProvider client={queryClient}>
      <ModelContext.Provider value={value}>{ui}</ModelContext.Provider>
    </QueryClientProvider>,
  );
  return { user };
}
