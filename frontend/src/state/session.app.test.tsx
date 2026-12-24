/** Lead, 24 Dec 2026: another user of the same page never sees or continues the work of the first one. */
import { screen, waitFor } from "@testing-library/react";
import { delay, http, HttpResponse } from "msw";
import { expect, it } from "vitest";
import { api } from "../api/client";
import { useChats } from "../features/questions/ask/chats";
import { server } from "../mocks/server";
import { renderApp } from "../test/render";
import { tokenOf } from "../test/token";
import { resetAuth, useAuth } from "./auth";

/** User 1 has an answer on the screen; then the server refuses the token at the next question. */
async function refusedInChat(first: string) {
  resetAuth(first);
  const app = renderApp("#ask");
  const { user } = app;
  await user.type(await screen.findByLabelText("Your question"), "Net sales over time{Enter}");
  await screen.findByRole("heading", { level: 1, name: "Net sales by month" });
  const seen: string[] = [];
  server.events.on("request:start", ({ request }) => {
    seen.push(new URL(request.url).pathname.replace("/api", "") + " " + (request.headers.get("Authorization") ?? "").replace("Bearer ", ""));
  });
  server.use(
    http.all("/api/*", ({ request }) =>
      request.headers.get("Authorization") === "Bearer " + first ? HttpResponse.json({ detail: "unauthorized" }, { status: 401 }) : undefined,
    ),
  );
  await user.type(screen.getByLabelText("Your question"), "A private question{Enter}");
  await screen.findByRole("dialog", { name: "Paste your access token" });
  return { ...app, seen };
}
const paste = async (user: Awaited<ReturnType<typeof refusedInChat>>["user"], token: string) => {
  await user.click(screen.getByLabelText("Access token"));
  await user.paste(token);
  await user.keyboard("{Enter}");
};

it("the same user with a new token: the chats stay and the waiting question goes on", async () => {
  const { user, seen } = await refusedInChat(tokenOf("user_é1"));
  const next = tokenOf("user_é1", "tenant_a", { exp: 2 });
  await paste(user, next);
  expect(await screen.findByRole("heading", { level: 1, name: "Net sales by month" })).toBeVisible();
  await waitFor(() => { expect(seen).toContain("/ask/stream " + next); });
});

it.each([
  ["another user", tokenOf("user_1"), tokenOf("user_2")],
  ["the same name at another client", tokenOf("user_1"), tokenOf("user_1", "tenant_b")],
  ["a new token that cannot be read", tokenOf("user_1"), "not-a-token"],
  ["an old token that cannot be read", "not-a-token", tokenOf("user_1")],
  ["a token without a user", tokenOf("user_1"), tokenOf("")],
])("%s: everything is cleared and the waiting question is not sent", async (_, first, next) => {
  const { user, seen } = await refusedInChat(first);
  await paste(user, next);
  expect(await screen.findByRole("heading", { name: "What would you like to know?" })).toBeVisible();
  expect(useChats.getState()).toEqual({ chats: {}, info: {} });
  expect(screen.queryByText("A private question")).toBeNull();
  expect(screen.queryByText("Net sales by month")).toBeNull();
  // all loaded data is read again, with the new token
  await waitFor(() => { expect(seen).toEqual(expect.arrayContaining(["/me " + next, "/conversations " + next])); });
  await delay(30);
  expect(seen).not.toContain("/ask/stream " + next);
  expect(location.hash).toBe("#ask");
});

it("a reply that arrives after the change is thrown away", async () => {
  resetAuth(tokenOf("user_1"));
  let answer: () => void = () => undefined;
  const wait = new Promise<void>((resolve) => { answer = resolve; });
  server.use(http.get("/api/conversations/:id/turns", async () => { await wait; return undefined; }));
  const late = api.turns("c-1");
  late.catch(() => undefined);
  await delay(20);
  void useAuth.getState().renew(tokenOf("user_1")).catch(() => undefined);
  useAuth.getState().setToken(tokenOf("user_2"));
  answer();
  await expect(late).rejects.toMatchObject({ code: "session_changed" });
});

it("a live answer shows its date when the first line has it, else nothing", async () => {
  const { ndjson } = await import("../mocks/stream");
  let text: string | null = "Mar 15, 2025, 12:00 PM";
  server.use(http.post("/api/ask/stream", () => ndjson([{ type: "accepted", turn_id: "t", conversation_id: "c", asked_at_text: text }], { broken: true })));
  const { user } = renderApp("#ask");
  await user.type(await screen.findByLabelText("Your question"), "One{Enter}");
  expect(await screen.findByText("Mar 15, 2025, 12:00 PM")).toBeVisible();
  text = null;
  await user.type(await screen.findByLabelText("Your question"), "Two{Enter}");
  await screen.findByText("Two");
  await delay(60);
  expect(screen.getAllByText("Mar 15, 2025, 12:00 PM")).toHaveLength(1);
});
