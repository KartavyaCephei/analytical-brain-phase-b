import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { useState, type ReactNode } from "react";
import { BrowserRouter, MemoryRouter } from "react-router";

type AppProvidersProps = {
  children: ReactNode;
  /** Tests pass a starting address; the real app reads it from the browser. */
  initialPath?: string;
  /** Tests pass a client without retries. */
  queryClient?: QueryClient;
};

function createQueryClient(): QueryClient {
  return new QueryClient({
    defaultOptions: {
      queries: { retry: 2, staleTime: 30_000, refetchOnWindowFocus: false },
    },
  });
}

/** Everything every screen needs: data loading/caching and page routing. */
export function AppProviders({ children, initialPath, queryClient }: AppProvidersProps) {
  const [client] = useState(() => queryClient ?? createQueryClient());

  const router =
    initialPath === undefined ? (
      <BrowserRouter>{children}</BrowserRouter>
    ) : (
      <MemoryRouter initialEntries={[initialPath]}>{children}</MemoryRouter>
    );

  return <QueryClientProvider client={client}>{router}</QueryClientProvider>;
}
