import { act, screen, waitFor, within } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { afterEach, expect, it, vi } from "vitest";
import { server } from "../../../mocks/server";
import { renderApp } from "../../../test/render";
import { features } from "../shell/features";

function requests() {
  const seen: string[] = [];
  server.events.on("request:start", ({ request }) => {
    const url = new URL(request.url);
    seen.push(request.method + " " + url.pathname.replace("/api", "") + url.search);
  });
  return seen;
}
const questions = () => screen.getAllByText(/^Question \d+$/, { selector: "p" }).map((x) => x.textContent.replace("Question ", ""));
const upTo = (from: number, to: number) => Array.from({ length: to - from + 1 }, (_, i) => String(from + i));
afterEach(() => {
  vi.restoreAllMocks();
  features.history = true;
});

it("CNV-5, CNV-6, CNV-7: opens the newest 10 turns; scrolling up loads each older page once, 10, 10, 5", async () => {
  let reach: () => void = () => undefined;
  vi.spyOn(window, "IntersectionObserver").mockImplementation(function (this: IntersectionObserver, callback: IntersectionObserverCallback) {
    reach = () => { callback([{ isIntersecting: true } as IntersectionObserverEntry], this); };
    return { observe: () => undefined, disconnect: () => undefined } as unknown as IntersectionObserver;
  });
  const seen = requests();
  renderApp("#chat/c-1");
  await waitFor(() => { expect(questions()).toEqual(upTo(16, 25)); });
  expect(screen.getByRole("heading", { name: "Answer 25: €25,000" })).toBeVisible();
  expect(screen.getByText("22 December 2026, 10:25")).toBeVisible();
  act(() => { reach(); reach(); });
  await waitFor(() => { expect(questions()).toEqual(upTo(6, 25)); });
  act(() => { reach(); });
  await waitFor(() => { expect(questions()).toEqual(upTo(1, 25)); });
  expect(screen.queryByRole("button", { name: "Show older questions" })).toBeNull();
  expect(seen.filter((s) => s.includes("/turns"))).toEqual([
    "GET /conversations/c-1/turns", "GET /conversations/c-1/turns?before_seq=16", "GET /conversations/c-1/turns?before_seq=6",
  ]);
  expect(seen.some((s) => s.startsWith("POST"))).toBe(false);
});

it("CNV-9, CNV-15, CNV-16: hidden turn, expired question back and the stored verdict", async () => {
  renderApp("#chat/c-2");
  expect(await screen.findByText("You no longer have access to this answer.")).toBeVisible();
  expect(screen.getByText("Show margin by store")).toBeVisible();
  expect(screen.getByRole("button", { name: "Correct" })).toHaveAttribute("aria-pressed", "true");
  expect(screen.getByText("Marked as correct. Thank you.")).toBeVisible();
  expect(screen.getByRole("button", { name: "Units sold" })).toBeDisabled();
});

it("CNV-12: a follow-up in an old chat goes on in the same conversation", async () => {
  const seen: unknown[] = [];
  server.events.on("request:start", ({ request }) => {
    if (request.method === "POST") void request.clone().json().then((b) => seen.push(b));
  });
  const { user } = renderApp("#chat/c-1");
  await screen.findByRole("heading", { name: "Answer 25: €25,000" });
  await user.type(screen.getByLabelText("Your question"), "How many orders were there in November?{Enter}");
  expect(await screen.findByRole("heading", { name: /There were/ })).toBeVisible();
  expect(seen).toEqual([{ question: "How many orders were there in November?", session_id: "c-1" }]);
  expect(questions()).toHaveLength(10);
});

it("CNV-8: the rail opens a chat; the page searches, filters and shows more", async () => {
  const seen = requests();
  const { user } = renderApp("#ask");
  const rail = await screen.findByRole("navigation", { name: "Chat history" });
  await user.click(await within(rail).findByRole("button", { name: /product range/ }));
  expect(location.hash).toBe("#chat/c-3");
  await user.click(within(rail).getByRole("button", { name: /All conversations/ }));
  expect(await screen.findByRole("heading", { level: 1, name: "Conversations" })).toBeVisible();
  expect(await screen.findByText("Orders in week 1")).toBeVisible();
  expect(screen.queryByText("Orders in week 20")).toBeNull();
  await user.click(screen.getByRole("button", { name: "Show more" }));
  expect(await screen.findByText("Orders in week 20")).toBeVisible();
  expect(screen.queryByRole("button", { name: "Show more" })).toBeNull();
  await user.click(screen.getByRole("button", { name: "Saved" }));
  await waitFor(() => { expect(screen.queryByText("Orders in week 1")).toBeNull(); });
  expect(await screen.findByText("How many orders did the North region have?")).toBeVisible();
  await user.click(screen.getByRole("button", { name: "All" }));
  await user.type(screen.getByLabelText("Search conversations"), "week 7");
  await waitFor(() => { expect(screen.queryByText("Orders in week 1")).toBeNull(); });
  expect(await screen.findByText("Orders in week 7")).toBeVisible();
  // It waits until the user stops typing: one request for the word, not one for each letter.
  expect(seen.filter((s) => s.includes("q=")).length).toBeLessThan(4);
});

it("saves a chat and takes it back, in the header and in the list", async () => {
  const seen = requests();
  const { user } = renderApp("#chat/c-3");
  const button = await screen.findByRole("button", { name: "Save conversation" });
  expect(button).toHaveAttribute("aria-pressed", "false");
  await user.click(button);
  await waitFor(() => { expect(button).toHaveAttribute("aria-pressed", "true"); });
  await user.click(await screen.findByRole("button", { name: /All conversations/ }));
  const inList = await screen.findByRole("button", { name: /^Save conversation: Which product range/ });
  await waitFor(() => { expect(inList).toHaveAttribute("aria-pressed", "true"); });
  await user.click(inList);
  await waitFor(() => { expect(inList).toHaveAttribute("aria-pressed", "false"); });
  expect(seen.filter((s) => s.startsWith("PUT"))).toHaveLength(2);
});

it("Ctrl+K opens the drawer, and a chat opens from it", async () => {
  const { user } = renderApp("#ask");
  await screen.findByLabelText("Your question");
  await user.keyboard("{Control>}k{/Control}");
  const drawer = await screen.findByRole("dialog", { name: "Conversations" });
  expect(within(drawer).getByLabelText("Search conversations")).toHaveFocus();
  await user.click(await within(drawer).findByRole("button", { name: /^Dec 19/ }));
  expect(location.hash).toBe("#chat/c-2");
  expect(screen.queryByRole("dialog")).toBeNull();
});

it("a new question comes into the rail", async () => {
  const { user } = renderApp("#ask");
  await user.type(await screen.findByLabelText("Your question"), "Net sales over time{Enter}");
  const rail = screen.getByRole("navigation", { name: "Chat history" });
  const entry = await within(rail).findByRole("button", { name: "Net sales over time" });
  expect(entry).toHaveAttribute("aria-current", "page");
});

it("a chat that does not exist, or of another user, says so", async () => {
  renderApp("#chat/not-here");
  expect(await screen.findByRole("alert")).toHaveTextContent("This was not found.");
});

it("PRG-7: after a lost connection the stored answer can be fetched, without a new question", async () => {
  const seen = requests();
  const { user } = renderApp("#ask");
  await user.type(await screen.findByLabelText("Your question"), "The connection breaks here{Enter}");
  await user.click(await screen.findByRole("button", { name: "Look for the answer" }));
  expect(await screen.findByRole("heading", { level: 1, name: /Net sales fell/ })).toBeVisible();
  expect(seen.filter((s) => s.startsWith("POST"))).toHaveLength(1);
});

it("PRG-7: an answer that is not ready yet leaves the turn as it is", async () => {
  const { user } = renderApp("#ask");
  await user.type(await screen.findByLabelText("Your question"), "The connection breaks here{Enter}");
  const look = await screen.findByRole("button", { name: "Look for the answer" });
  server.use(http.get("/api/conversations/:id/turns", () => HttpResponse.json({ detail: "not_found" }, { status: 404 })));
  await user.click(look);
  expect(await screen.findByText("The answer is not ready yet. Look again in a moment.")).toBeVisible();
  expect(screen.getByRole("button", { name: "Ask again" })).toBeEnabled();
});

it("without the server part (normal build) there is no rail and an unknown chat opens the Ask page", async () => {
  features.history = false;
  const seen = requests();
  renderApp("#chat/not-here");
  expect(await screen.findByRole("heading", { name: "What would you like to know?" })).toBeVisible();
  expect(screen.queryByRole("navigation", { name: "Chat history" })).toBeNull();
  expect(seen).toEqual(["GET /me"]);
});

const old = (id: string, card: object) => ({
  turn_id: id, trace_id: "r", turn_summary: null, zz_unknown_key: 1,
  answers: [{ sub_question_id: "sq_1", question_span: "q", route: "data", narrative: null, narrative_notice: null, how_made: null, verdict_target_id: id + ":sq_1", ...card }],
});
it("UI-14: stored answers without the fields of today are shown; a detailed verdict counts as wrong", async () => {
  const cards = [
    { status: "ok", narrative: "An old text." }, { status: "empty" }, { status: "error" }, { status: "policy_denied" },
    { status: "partial" }, { status: "schema_drift" }, { status: "not_covered", route: "not_covered" },
    { status: "clarify", route: "clarify", clarify_question: "Which one?", clarify_state_id: "s" },
  ];
  server.use(http.get("/api/conversations/:id/turns", () => HttpResponse.json({
    conversation_id: "c-old", saved: false, older_before_seq: null,
    turns: cards.map((c, i) => ({
      seq: i + 1, turn_id: "t" + String(i), question: "Old " + c.status, asked_at_text: "Mar 15, 2025, 12:00 PM", state: "shown",
      response: old("t" + String(i), c), verdicts: i === 0 ? { "t0:sq_1": "wrong_time" } : {},
    })),
  })));
  renderApp("#chat/c-old");
  expect(await screen.findByText("An old text.")).toBeVisible();
  for (const c of cards) expect(screen.getByText("Old " + c.status)).toBeVisible();
  expect(screen.getByText("Which one?")).toBeVisible();
  expect(screen.getAllByRole("button", { name: "Wrong" })[0]).toHaveAttribute("aria-pressed", "true");
});
