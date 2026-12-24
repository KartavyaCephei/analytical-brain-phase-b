import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { delay, http, HttpResponse } from "msw";
import { afterEach, expect, it, vi } from "vitest";
import { boardOptions, forgetBoards } from "../../../mocks/boards";
import { server } from "../../../mocks/server";
import { BoardScreen } from "./BoardScreen";

afterEach(forgetBoards);

type Sent = { at: string; body: unknown };
function open(hash = "#board/b-1") {
  const seen: Sent[] = [];
  server.events.on("request:start", ({ request }) => {
    const at = request.method + " " + new URL(request.url).pathname.replace("/api", "");
    const sent: Sent = { at, body: undefined };
    seen.push(sent);
    if (request.method !== "GET") void request.clone().text().then((t) => (sent.body = t ? (JSON.parse(t) as unknown) : null));
  });
  history.replaceState(null, "", hash);
  const view = render(
    <QueryClientProvider client={new QueryClient()}>
      <BoardScreen id={hash.split("/")[1] ?? ""} />
    </QueryClientProvider>,
  );
  const count = (at: string) => seen.filter((s) => s.at === at).length;
  const bodies = (at: string) => seen.filter((s) => s.at === at).map((s) => s.body);
  return { seen, count, bodies, user: userEvent.setup(), view };
}
const failed = () => HttpResponse.json({ detail: "internal_error" }, { status: 500 });
const button = (name: string | RegExp) => screen.getByRole("button", { name });
const all = (name: string) => screen.getAllByRole("button", { name });
const titles = () =>
  screen
    .getAllByRole("heading", { level: 3 })
    .map((h) => h.textContent)
    .filter((t) => ["Net sales by region", "Net sales by month", "Regions by net sales"].includes(t));
const loaded = () =>
  waitFor(() => {
    expect(titles()).toEqual(["Net sales by region", "Net sales by month", "Regions by net sales"]);
  });
type Put = { title: string; revision: number; tiles: { tile_id: string; view_id: string; wide: boolean }[] };

it("shows every block; one that failed is tried again alone", async () => {
  server.use(http.post("/api/views/v-trend/run", failed, { once: true }));
  const { count, user } = open();
  expect(await screen.findByRole("alert")).toHaveTextContent("could not be loaded");
  expect(await screen.findByRole("heading", { name: "Net sales by region" })).toBeInTheDocument();
  await user.click(button("Try again"));
  await waitFor(() => {
    expect(screen.queryByRole("alert")).toBeNull();
  });
  expect(count("POST /views/v-trend/run")).toBe(2);
  expect(count("POST /views/v-regions/run")).toBe(1);
});

it("says that a dashboard was not found", async () => {
  open("#board/nope");
  expect(await screen.findByRole("alert")).toHaveTextContent("This was not found.");
});

it("DSH-2: two fast changes are saved one after the other, without a conflict", async () => {
  let running = 0;
  let most = 0;
  server.use(
    http.put("/api/boards/:id", async () => {
      most = Math.max(most, ++running);
      await delay(40);
      running--;
      return undefined;
    }),
  );
  const { count, bodies, user } = open("#board/b-1/edit=1");
  await loaded();
  await user.click(all("Move later")[0] as HTMLElement);
  await user.click(all("Resize block")[0] as HTMLElement);
  expect(screen.getByText("Studio · Saving…")).toBeInTheDocument();
  await screen.findByText("Studio · Saves automatically");
  const sent = bodies("PUT /boards/b-1") as Put[];
  expect(sent.map((s) => s.revision)).toEqual([1, 2]);
  expect(sent[1]?.tiles.map((t) => [t.tile_id, t.wide])).toEqual([["t-2", true], ["t-1", false], ["t-3", true]]);
  expect(most).toBe(1);
  expect(screen.queryByRole("alert")).toBeNull();
  expect(count("POST /views/v-regions/run")).toBe(1);
});

it("DSH-2: drag and drop moves a block", async () => {
  const { bodies } = open("#board/b-1/edit=1");
  await loaded();
  const tile = (name: string) => screen.getByRole("heading", { name }).closest("[draggable]") as HTMLElement;
  const dataTransfer = { setData: vi.fn() };
  fireEvent.dragStart(tile("Regions by net sales"), { dataTransfer });
  fireEvent.dragOver(tile("Net sales by region"), { dataTransfer });
  fireEvent.drop(tile("Net sales by region"), { dataTransfer });
  await waitFor(() => {
    expect((bodies("PUT /boards/b-1") as Put[])[0]?.tiles.map((t) => t.tile_id)).toEqual(["t-3", "t-1", "t-2"]);
  });
  expect(titles()[0]).toBe("Regions by net sales");
});

it("adds a block: the view is made, then the layout is saved; the next change has the new tile_id", async () => {
  const { count, bodies, user } = open("#board/b-1/edit=1");
  await loaded();
  await user.click(await screen.findByRole("button", { name: "Performance" }));
  expect(await screen.findByRole("heading", { name: "Performance" })).toBeInTheDocument();
  await screen.findByText("Studio · Saves automatically");
  expect(bodies("POST /views")).toEqual([{ standard: "kpis", area: "sales" }]);
  const first = (bodies("PUT /boards/b-1") as Put[])[0];
  expect(first?.tiles.at(-1)).toEqual({ tile_id: "", view_id: "std:sales:kpis", wide: false });
  await user.click(all("Resize block")[0] as HTMLElement);
  await waitFor(() => {
    expect(count("PUT /boards/b-1")).toBe(2);
  });
  await screen.findByText("Studio · Saves automatically");
  expect((bodies("PUT /boards/b-1") as Put[])[1]?.tiles.at(-1)?.tile_id).toMatch(/^t-new-/);
  expect(count("POST /views/std%3Asales%3Akpis/run")).toBe(1);
});

it("shows the sentence of limit_reached and drops the block that was not saved", async () => {
  server.use(http.put("/api/boards/:id", () => HttpResponse.json({ detail: "limit_reached" }, { status: 422 })));
  const { user } = open("#board/b-1/edit=1");
  await loaded();
  await user.click(await screen.findByRole("button", { name: "Performance" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("The limit is reached.");
  expect(screen.queryByRole("heading", { name: "Performance" })).toBeNull();
});

it("with no blocks to choose there is no add bar, but a sentence", async () => {
  server.use(http.get("/api/boards", () => HttpResponse.json({ boards: [], options: { areas: [] } })));
  open("#board/b-1/edit=1");
  expect(await screen.findByText("You can add a block by saving one from an answer.")).toBeInTheDocument();
  expect(screen.queryByRole("group", { name: "Add a block" })).toBeNull();
});

it("renames with a trimmed title", async () => {
  const { bodies, user } = open("#board/b-1/edit=1");
  await loaded();
  const input = screen.getByLabelText("Dashboard title");
  await user.clear(input);
  await user.type(input, "  Weekly  {Enter}");
  await waitFor(() => {
    expect((bodies("PUT /boards/b-1") as Put[])[0]?.title).toBe("Weekly");
  });
  expect(screen.getByRole("heading", { level: 1, name: "Weekly" })).toBeInTheDocument();
});

it("409: loads the dashboard again, says so and drops the local change", async () => {
  const { count, user } = open("#board/b-1/edit=1");
  await loaded();
  server.use(
    http.put("/api/boards/:id", () => HttpResponse.json({ detail: "conflict" }, { status: 409 }), { once: true }),
  );
  await user.click(all("Remove block")[0] as HTMLElement);
  expect(await screen.findByRole("alert")).toHaveTextContent("changed elsewhere");
  await loaded();
  expect(count("GET /boards/b-1")).toBe(2);
});

it("a failed save is shown, keeps the change and can be tried again", async () => {
  server.use(http.put("/api/boards/:id", failed, { once: true }));
  const { bodies, user } = open("#board/b-1/edit=1");
  await loaded();
  await user.click(all("Remove block")[0] as HTMLElement);
  expect(await screen.findByRole("alert")).toHaveTextContent("not saved");
  expect(screen.getByText("Studio · Not saved")).toBeInTheDocument();
  expect(screen.queryByText("Studio · Saves automatically")).toBeNull();
  expect(screen.queryByRole("heading", { name: "Net sales by region" })).toBeNull();
  await user.click(button("Try again"));
  await screen.findByText("Studio · Saves automatically");
  expect(screen.queryByRole("alert")).toBeNull();
  expect((bodies("PUT /boards/b-1") as Put[]).map((b) => b.tiles.length)).toEqual([2, 2]);
});

it("DSH-5: filters are in the URL, in each run body, survive a reload, and Reset clears them", async () => {
  const { bodies, user, view } = open();
  await loaded();
  await user.selectOptions(screen.getByLabelText("Period"), "Last 30 days");
  await user.selectOptions(await screen.findByLabelText("Region"), "North");
  await waitFor(() => {
    expect(bodies("POST /views/v-trend/run").at(-1)).toEqual({ period_days: 30, filters: [{ dimension: "d.region", value: "North" }] });
  });
  expect(bodies("POST /views/v-trend/run")[0]).toEqual({});
  const hash = location.hash;
  expect(hash).toBe("#board/b-1/period=30&f.d.region=North");
  view.unmount();

  const again = open(hash);
  await waitFor(() => {
    expect(screen.getByLabelText("Period")).toHaveValue("30");
  });
  expect(await screen.findByLabelText("Region")).toHaveValue("North");
  await waitFor(() => {
    expect(again.bodies("POST /views/v-trend/run")[0]).toEqual({ period_days: 30, filters: [{ dimension: "d.region", value: "North" }] });
  });
  await again.user.click(button("Reset"));
  await waitFor(() => {
    expect(screen.getByLabelText("Period")).toHaveValue("");
  });
  expect(location.hash).toBe("#board/b-1");
});

it("follows Back", async () => {
  open("#board/b-1/period=7");
  await loaded();
  history.replaceState(null, "", "#board/b-1");
  fireEvent(window, new HashChangeEvent("hashchange"));
  expect(screen.getByLabelText("Period")).toHaveValue("");
});

it("leaves out a filter whose values cannot be read, and says when a list is not complete", async () => {
  server.use(http.get("/api/values", failed));
  const first = open();
  await loaded();
  await waitFor(() => {
    expect(first.count("GET /values")).toBe(1);
  });
  expect(screen.queryByLabelText("Region")).toBeNull();
  first.view.unmount();
  server.use(http.get("/api/values", () => HttpResponse.json({ label: "Region", values: [], truncated: true })));
  open();
  expect(await screen.findByText("Not all values of Region are listed.")).toBeInTheDocument();
});

it("DSH-1: pins and sets and resets the start page", async () => {
  const { bodies, user } = open();
  await loaded();
  await user.click(button("Unpin"));
  expect(await screen.findByRole("button", { name: "Pin" })).toBeInTheDocument();
  await user.click(button("Set as start page"));
  await user.click(await screen.findByRole("button", { name: "Reset start page" }));
  expect(await screen.findByRole("button", { name: "Set as start page" })).toBeInTheDocument();
  expect(bodies("PUT /boards/b-1/pin")).toEqual([{ pinned: false }]);
  expect(bodies("PUT /preferences/start-page")).toEqual([{ board_id: "b-1" }, { board_id: null }]);
});

it("deletes after the question and goes back to the list", async () => {
  const { count, user } = open();
  await loaded();
  await user.click(button("Delete dashboard"));
  expect(screen.getByRole("dialog")).toHaveTextContent("Delete this dashboard?");
  await user.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Delete" }));
  await waitFor(() => {
    expect(location.hash).toBe("#boards");
  });
  expect(count("DELETE /boards/b-1")).toBe(1);
  expect(boardOptions.areas).toHaveLength(1);
});
