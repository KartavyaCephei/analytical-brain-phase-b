import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { afterEach, expect, it, vi } from "vitest";
import { forgetBoards } from "../../../mocks/boards";
import { server } from "../../../mocks/server";
import { SaveDialog } from "./SaveDialog";

afterEach(forgetBoards);

function open() {
  const seen: { at: string; body: unknown }[] = [];
  server.events.on("request:start", ({ request }) => {
    const sent = { at: request.method + " " + new URL(request.url).pathname.replace("/api", ""), body: undefined as unknown };
    seen.push(sent);
    if (request.method !== "GET") void request.clone().json().then((b: unknown) => (sent.body = b));
  });
  const close = vi.fn();
  render(
    <QueryClientProvider client={new QueryClient()}>
      <SaveDialog viewId="v-pin-1" title="My block" close={close} />
    </QueryClientProvider>,
  );
  return { seen, close, user: userEvent.setup() };
}
const conflict = () => HttpResponse.json({ detail: "conflict" }, { status: 409 });
const save = () => screen.getByRole("button", { name: "Save" });
const count = (seen: { at: string }[], at: string) => seen.filter((s) => s.at === at).length;

it("adds a tile to the chosen dashboard and links to it", async () => {
  const { seen, user, close } = open();
  await user.selectOptions(await screen.findByLabelText("Dashboard"), "Regional reach");
  await user.click(save());
  expect(await screen.findByText("Saved to Regional reach")).toBeInTheDocument();
  const put = seen.find((s) => s.at === "PUT /boards/b-2")?.body as { revision: number; tiles: unknown[] };
  expect(put.revision).toBe(1);
  expect(put.tiles.at(-1)).toEqual({ tile_id: "", view_id: "v-pin-1", wide: false });
  const link = screen.getByRole("link", { name: "Open Regional reach" });
  expect(link).toHaveAttribute("href", "#board/b-2");
  await user.click(link);
  expect(close).toHaveBeenCalled();
});

it("makes a new dashboard with a trimmed name", async () => {
  const { seen, user } = open();
  await user.selectOptions(await screen.findByLabelText("Dashboard"), "New dashboard");
  await user.type(screen.getByLabelText("Dashboard name"), "  Weekly ");
  await user.dblClick(save());
  expect(await screen.findByText("Saved to Weekly")).toBeInTheDocument();
  expect(count(seen, "POST /boards")).toBe(1);
  expect(seen.find((s) => s.at === "POST /boards")?.body).toEqual({
    title: "Weekly",
    tiles: [{ tile_id: "", view_id: "v-pin-1", wide: false }],
  });
});

it("after a conflict reads again and tries one more time", async () => {
  server.use(http.put("/api/boards/:id", conflict, { once: true }));
  const { seen, user } = open();
  await screen.findByLabelText("Dashboard");
  await user.click(save());
  expect(await screen.findByText("Saved to Sales overview")).toBeInTheDocument();
  expect(count(seen, "PUT /boards/b-1")).toBe(2);
  expect(count(seen, "GET /boards/b-1")).toBe(2);
});

it("shows the sentence after a second conflict and keeps the typed name after a failure", async () => {
  server.use(http.put("/api/boards/:id", conflict));
  const { seen, user } = open();
  await screen.findByLabelText("Dashboard");
  await user.click(save());
  expect(await screen.findByRole("alert")).toHaveTextContent("changed in another window");
  expect(count(seen, "PUT /boards/b-1")).toBe(2);
  server.use(http.post("/api/boards", () => HttpResponse.json({ detail: "limit_reached" }, { status: 422 })));
  await user.selectOptions(screen.getByLabelText("Dashboard"), "New dashboard");
  await user.type(screen.getByLabelText("Dashboard name"), "Weekly");
  await user.click(save());
  await waitFor(() => {
    expect(screen.getByRole("alert")).toHaveTextContent("The limit is reached.");
  });
  expect(screen.getByLabelText("Dashboard name")).toHaveValue("Weekly");
});
