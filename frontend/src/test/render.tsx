import { QueryClient } from "@tanstack/react-query";
import { render } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { App } from "../App";
import { AppProviders } from "../AppProviders";
import { LocationProbe } from "./LocationProbe";

/** Render the whole app at an address, with mocked API (MSW) and no request retries. */
export function renderApp(path: string) {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  const user = userEvent.setup();
  const view = render(
    <AppProviders initialPath={path} queryClient={queryClient}>
      <App continueDelayMs={0} />
      <LocationProbe />
    </AppProviders>,
  );
  return { user, queryClient, ...view };
}
