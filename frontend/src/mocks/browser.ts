/** Mock mode in the browser: `npm run dev:mocks` and Playwright. */
import { setupWorker } from "msw/browser";
import { useAuth } from "../state/auth";
import { handlers } from "./handlers";

export async function startMocks(): Promise<void> {
  // `?token=ask` shows the screen "Paste your access token".
  if (new URLSearchParams(location.search).get("token") !== "ask") useAuth.getState().setToken("mock-token");
  await setupWorker(...handlers).start({ onUnhandledFrame: "bypass", quiet: true });
}
