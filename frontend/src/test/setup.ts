import "@testing-library/jest-dom/vitest";
import { cleanup } from "@testing-library/react";
import { afterAll, afterEach, beforeAll } from "vitest";
import { resetMockState } from "../mocks/handlers";
import { server } from "../mocks/server";
import { resetAuth } from "../state/auth";
import { useSession } from "../state/session";

beforeAll(() => {
  server.listen({ onUnhandledFrame: "error" });
  // jsdom does not lay out pages; screens may scroll a result into view.
  Element.prototype.scrollIntoView = () => undefined;
});

afterEach(() => {
  cleanup();
  server.resetHandlers();
  server.events.removeAllListeners();
  resetMockState();
  useSession.setState({ companyName: null });
  resetAuth();
});

afterAll(() => {
  server.close();
});
