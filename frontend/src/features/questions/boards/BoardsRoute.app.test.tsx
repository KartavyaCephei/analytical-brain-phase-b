import { screen, waitFor, within } from "@testing-library/react";
import { delay, http, HttpResponse } from "msw";
import { afterEach, beforeEach, expect, it } from "vitest";
import { boards } from "../../../mocks/boards";
import { server } from "../../../mocks/server";
import { renderApp } from "../../../test/render";
import { features } from "../shell/features";

const before = features.boards;
beforeEach(() => { features.boards = true; });
afterEach(() => { features.boards = before; });

const started = (wait = 0) =>
  http.get("/api/boards", async () => {
    await delay(wait);
    return HttpResponse.json({ boards: boards.map((b) => ({ ...b, start_page: b.board_id === "b-2" })), options: { areas: [] } });
  });
const ask = () => screen.findByRole("heading", { name: "What would you like to know?" });

it("the menu opens the dashboards, and a dashboard keeps the entry marked", async () => {
  const { user } = renderApp("#ask");
  await user.click(await screen.findByRole("button", { name: "Dashboards" }));
  await user.click(await screen.findByRole("button", { name: "Regional reach" }));
  expect(await screen.findByRole("heading", { level: 1, name: "Regional reach" })).toBeVisible();
  expect(location.hash).toBe("#board/b-2");
  expect(within(screen.getByRole("navigation", { name: "Pages" })).getByRole("button", { name: "Dashboards" })).toHaveAttribute("aria-current", "page");
});

it("DSH-6: the start page opens when the address has no screen", async () => {
  server.use(started());
  renderApp();
  expect(await screen.findByRole("heading", { level: 1, name: "Regional reach" })).toBeVisible();
  expect(location.hash).toBe("#board/b-2");
});

it("DSH-6: an address with a screen wins, and so does a page that is opened while the list loads", async () => {
  server.use(started());
  const first = renderApp("#ask");
  expect(await ask()).toBeVisible();
  await delay(50);
  expect(location.hash).toBe("#ask");
  first.unmount();
  server.use(started(80));
  const { user } = renderApp();
  await user.click(await screen.findByRole("button", { name: "Dashboards" }));
  await delay(150);
  expect(location.hash).toBe("#boards");
});

it("DSH-6: without a start page, or when the list fails, the Ask page opens", async () => {
  const first = renderApp();
  expect(await ask()).toBeVisible();
  first.unmount();
  server.use(http.get("/api/boards", () => HttpResponse.json({ detail: "internal_error" }, { status: 500 })));
  renderApp();
  expect(await ask()).toBeVisible();
});

it("without the server part there is no menu entry, no screen and no request", async () => {
  features.boards = false;
  let asked = 0;
  server.use(http.get("/api/boards", () => { asked++; return HttpResponse.json({ boards: [], options: { areas: [] } }); }));
  renderApp("#boards");
  expect(await ask()).toBeVisible();
  expect(screen.queryByRole("button", { name: "Dashboards" })).toBeNull();
  expect(asked).toBe(0);
});

it("DSH-4: a pin asks for the dashboard, and the dialog can be opened again", async () => {
  const { user } = renderApp("#chat/c-2");
  await user.click((await screen.findAllByRole("button", { name: /^Pin / }))[0] as HTMLElement);
  const dialog = await screen.findByRole("dialog", { name: "Save to dashboard" });
  await user.click(within(dialog).getByRole("button", { name: /close/i }));
  await waitFor(() => { expect(screen.queryByRole("dialog")).toBeNull(); });
  await user.click(screen.getByRole("button", { name: /^Add to dashboard/ }));
  await user.click(await screen.findByRole("button", { name: "Save" }));
  expect(await screen.findByText("Saved to Sales overview")).toBeVisible();
});
