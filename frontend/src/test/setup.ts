import { configure } from "@testing-library/react";
import "@testing-library/jest-dom/vitest";
import { cleanup } from "@testing-library/react";
import { afterAll, afterEach, beforeAll, beforeEach } from "vitest";
import { useChats } from "../features/questions/ask/chats";
import { forgetBoards } from "../mocks/boards";
import { forgetConversations } from "../mocks/conversations";
import { server } from "../mocks/server";
import { forgetWatch } from "../mocks/watch";
import { resetAuth } from "../state/auth";

// The first screen of a file is loaded and drawn while the computer runs the other files: 1 s is too short.
configure({ asyncUtilTimeout: 3000 });

beforeAll(() => {
  server.listen({ onUnhandledFrame: "error" });
  // jsdom has no layout, no media queries and no <dialog> methods.
  Element.prototype.scrollIntoView = () => undefined;
  window.scrollTo = () => undefined;
  window.matchMedia = ((query: string) => ({ matches: false, media: query })) as typeof window.matchMedia;
  window.IntersectionObserver = class {
    root = null;
    rootMargin = "";
    scrollMargin = "";
    thresholds = [];
    observe() {}
    unobserve() {}
    disconnect() {}
    takeRecords() {
      return [];
    }
  };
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
  useChats.setState({ chats: {}, info: {} });
  forgetConversations();
  forgetWatch();
  forgetBoards();
  history.replaceState(null, "", location.pathname);
  localStorage.clear();
});
afterAll(() => {
  server.close();
});
