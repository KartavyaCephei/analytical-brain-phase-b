import { screen, within } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { expect, it } from "vitest";
import type { Schemas } from "../../../api/client";
import { november } from "../../../mocks/answers";
import { reply } from "../../../mocks/make";
import { me } from "../../../mocks/me";
import { server } from "../../../mocks/server";
import { renderApp } from "../../../test/render";

function listen() {
  const sent: Schemas["AskBody"][] = [];
  server.use(
    http.post("/api/ask", async ({ request }) => {
      sent.push((await request.json()) as Schemas["AskBody"]);
      return HttpResponse.json(reply([november()]));
    }),
  );
  return sent;
}
const box = () => screen.findByLabelText("Your question");

it("ASK-101: shows the parts of /me, and leaves out a part without a value", async () => {
  const view = renderApp("#ask");
  expect(await screen.findByText("Sales · Example Stores")).toBeVisible();
  expect(screen.getAllByText("Data up to 30 November 2026").length).toBeGreaterThan(0);
  expect(screen.getByRole("link", { name: /Onboarding/ })).toHaveAttribute("href", me.onboarding_url);
  expect(within(screen.getByRole("group", { name: "Example questions" })).getAllByRole("button")).toHaveLength(3);
  view.unmount();
  server.use(http.get("/api/me", () => HttpResponse.json({ ...me, client_name: null, area_label: null, onboarding_url: null, data_as_of_text: null, examples: [] })));
  renderApp("#ask");
  expect(await screen.findByRole("heading", { name: "What would you like to know?" })).toBeVisible();
  expect(screen.queryByText(/Data up to|null|undefined/)).toBeNull();
  expect(screen.queryByRole("link", { name: /Onboarding/ })).toBeNull();
  expect(screen.queryByRole("group", { name: "Example questions" })).toBeNull();
});

it("a link that is no web address is not shown", async () => {
  server.use(http.get("/api/me", () => HttpResponse.json({ ...me, onboarding_url: "javascript:alert(1)" })));
  renderApp("#ask");
  await box();
  expect(screen.queryByRole("link", { name: /Onboarding/ })).toBeNull();
});

it("ASK-102, ASK-103: Enter sends, Shift+Enter does not; a follow-up keeps the conversation and shows its scope", async () => {
  const sent = listen();
  const { user } = renderApp("#ask");
  await user.type(await box(), "Line one{Shift>}{Enter}{/Shift}line two");
  expect(sent).toHaveLength(0);
  expect(screen.queryByText(/In context/)).toBeNull();
  await user.keyboard("{Enter}");
  expect(await screen.findByRole("heading", { name: "Net sales were €1,200,000 in November." })).toBeVisible();
  expect(location.hash).toBe("#chat/" + String(sent[0]?.session_id));
  expect(sent[0]?.question).toBe("Line one\nline two");
  expect(sent[0]?.session_id).toMatch(/^[A-Za-z0-9_-]{1,64}$/);
  expect(screen.getByText("In context · Net sales · All regions · November 2026")).toBeVisible();
  await user.click(screen.getByRole("button", { name: "Only North" }));
  await screen.findAllByRole("heading", { name: /Net sales were/ });
  expect(sent.map((s) => s.question)).toEqual(["Line one\nline two", "Only North"]);
  expect(sent[1]?.session_id).toBe(sent[0]?.session_id);
});

it("ASK-102: a new chat has a new id", async () => {
  const sent = listen();
  const { user } = renderApp("#ask");
  await user.type(await box(), "First{Enter}");
  await screen.findByRole("heading", { name: /Net sales were/ });
  await user.click(screen.getByRole("button", { name: "New chat" }));
  await user.type(await box(), "Second{Enter}");
  await screen.findByRole("heading", { name: /Net sales were/ });
  expect(sent[1]?.session_id).not.toBe(sent[0]?.session_id);
});

it("an unknown chat address opens the Ask page", async () => {
  renderApp("#chat/not-here");
  expect(await screen.findByRole("heading", { name: "What would you like to know?" })).toBeVisible();
});

it("ASK-113 case 5: an HTTP error shows its sentence, and Try again sends the same question", async () => {
  let calls = 0;
  server.use(
    http.post("/api/ask", () => (++calls === 1 ? HttpResponse.json({ detail: "internal_error" }, { status: 500 }) : HttpResponse.json(reply([november()])))),
  );
  const { user } = renderApp("#ask");
  await user.type(await box(), "Net sales{Enter}");
  expect(await screen.findByRole("alert")).toHaveTextContent("The server had an error.");
  await user.click(screen.getByRole("button", { name: "Try again" }));
  expect(await screen.findByRole("heading", { name: /Net sales were/ })).toBeVisible();
  expect(screen.queryByRole("alert")).toBeNull();
  expect(calls).toBe(2);
});

it("ASK-112: a used or expired question back says so, and offers no new try", async () => {
  server.use(http.post("/api/clarify", () => HttpResponse.json({ detail: "invalid_clarify_state" }, { status: 403 })));
  const { user } = renderApp("#ask");
  await user.type(await box(), "Show sales for North last month{Enter}");
  await user.click(await screen.findByRole("button", { name: "Units sold" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("This question can no longer be answered. Ask again.");
  expect(screen.queryByRole("button", { name: "Try again" })).toBeNull();
  expect(screen.getByRole("button", { name: "Units sold" })).toBeDisabled();
});
