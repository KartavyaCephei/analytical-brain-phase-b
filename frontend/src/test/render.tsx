import { render } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { App } from "../App";

/** The whole app at an address like "#ask", with the mock server. */
export function renderApp(hash = "") {
  history.replaceState(null, "", hash || location.pathname);
  return { user: userEvent.setup(), ...render(<App />) };
}
