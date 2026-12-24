import "@testing-library/jest-dom/vitest";
import { cleanup } from "@testing-library/react";
import { afterAll, afterEach, beforeAll, beforeEach } from "vitest";
import { useChats } from "../features/questions/ask/chats";
import { server } from "../mocks/server";
import { resetAuth } from "../state/auth";

beforeAll(() => {
  server.listen({ onUnhandledFrame: "error" });
  // jsdom has no layout, no media queries and no <dialog> methods.
  Element.prototype.scrollIntoView = () => undefined;
  window.scrollTo = () => undefined;
  window.matchMedia = ((query: string) => ({ matches: false, media: query })) as typeof window.matchMedia;
  window.ResizeObserver = class {
    observe() {}
    unobserve() {}
    disconnect() {}
  };
  HTMLDialogElement.prototype.showModal = function () {
    this.open = true;
  };
});
beforeEach(() => {
  resetAuth("test-token");
});
afterEach(() => {
  cleanup();
  server.resetHandlers();
  server.events.removeAllListeners();
  useChats.setState({ chats: {} });
  history.replaceState(null, "", location.pathname);
  localStorage.clear();
});
afterAll(() => {
  server.close();
});
