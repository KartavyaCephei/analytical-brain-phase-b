import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { delay, http, HttpResponse } from "msw";
import { afterEach, expect, it } from "vitest";
import { forgetBoards } from "../../../mocks/boards";
import { server } from "../../../mocks/server";
import { BoardsPage } from "./BoardsPage";

afterEach(forgetBoards);

function open() {
  const seen: string[] = [];
  server.events.on("request:start", ({ request }) => {
    seen.push(request.method + " " + new URL(request.url).pathname.replace("/api", ""));
  });
  render(
    <QueryClientProvider client={new QueryClient()}>
      <BoardsPage />
    </QueryClientProvider>,
  );
  return { seen, user: userEvent.setup() };
}
const failed = () => HttpResponse.json({ detail: "internal_error" }, { status: 500 });
const button = (name: string | RegExp) => screen.getByRole("button", { name });
const inDialog = (name: string) => within(screen.getByRole("dialog")).getByRole("button", { name });

it("loads, shows each dashboard, and runs the first two blocks as preview", async () => {
  const { seen } = open();
  expect(screen.getByText("Loading dashboards…")).toBeInTheDocument();
  expect(await screen.findByRole("button", { name: "Sales overview" })).toBeInTheDocument();
  await waitFor(() => {
    expect(seen.filter((s) => s === "POST /views/v-trend/run")).toHaveLength(1);
  });
  expect(seen).toContain("POST /views/v-regions/run");
});

it("a failed preview shows only its title", async () => {
  server.use(http.post("/api/views/:id/run", failed));
  open();
  const preview = await screen.findByRole("button", { name: "Preview Sales overview" });
  expect(within(preview).getByText("Net sales by region")).toBeInTheDocument();
  expect(screen.queryByRole("alert")).toBeNull();
});

it("says when there is none, and offers Try again after a failure", async () => {
  server.use(http.get("/api/boards", failed, { once: true }), http.get("/api/boards", () => HttpResponse.json({ boards: [], options: { areas: [] } })));
  const { user } = open();
  expect(await screen.findByRole("alert")).toHaveTextContent("The server had an error.");
  await user.click(button("Try again"));
  expect(await screen.findByText("No dashboards yet.")).toBeInTheDocument();
});

it("creates once and opens the new dashboard in editing", async () => {
  server.use(
    http.post("/api/boards", async () => {
      await delay(40);
      return undefined;
    }),
  );
  const { seen, user } = open();
  await screen.findByRole("button", { name: "Sales overview" });
  await user.click(button("Create dashboard"));
  await user.type(screen.getByLabelText("Dashboard name"), "Weekly");
  await user.dblClick(inDialog("Create dashboard"));
  await waitFor(() => {
    expect(location.hash).toMatch(/^#board\/b-new-\d+\/edit=1$/);
  });
  expect(seen.filter((s) => s === "POST /boards")).toHaveLength(1);
});

it("a failed create keeps the dialog with the name and a sentence", async () => {
  server.use(http.post("/api/boards", failed));
  const { user } = open();
  await screen.findByRole("button", { name: "Sales overview" });
  await user.click(button("Create dashboard"));
  await user.type(screen.getByLabelText("Dashboard name"), "Weekly");
  await user.click(inDialog("Create dashboard"));
  expect(await within(screen.getByRole("dialog")).findByRole("alert")).toHaveTextContent("The server had an error.");
  expect(screen.getByLabelText("Dashboard name")).toHaveValue("Weekly");
});

it("opens, edits and pins", async () => {
  const { seen, user } = open();
  await screen.findByRole("button", { name: "Regional reach" });
  await user.click(button("Pin dashboard: Regional reach"));
  await waitFor(() => {
    expect(button("Pin dashboard: Regional reach")).toHaveAttribute("aria-pressed", "true");
  });
  expect(seen).toContain("PUT /boards/b-2/pin");
  await user.click(button("Regional reach"));
  expect(location.hash).toBe("#board/b-2");
  await user.click(screen.getAllByRole("button", { name: "Edit layout" })[0] as HTMLElement);
  expect(location.hash).toBe("#board/b-2/edit=1");
});

it("deletes after the question; a dashboard that is gone counts as deleted", async () => {
  const { seen, user } = open();
  await screen.findByRole("button", { name: "Regional reach" });
  await user.click(button("Delete dashboard: Regional reach"));
  expect(screen.getByRole("dialog")).toHaveTextContent("Delete this dashboard?");
  await user.click(inDialog("Delete"));
  await waitFor(() => {
    expect(screen.queryByRole("button", { name: "Regional reach" })).toBeNull();
  });
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(seen).toContain("DELETE /boards/b-2");

  server.use(http.delete("/api/boards/:id", () => HttpResponse.json({ detail: "not_found" }, { status: 404 })));
  await user.click(button("Delete dashboard: Quarterly plan"));
  await user.click(inDialog("Delete"));
  await waitFor(() => {
    expect(screen.queryByRole("dialog")).toBeNull();
  });
});

it("a failed delete keeps the question open", async () => {
  server.use(http.delete("/api/boards/:id", failed));
  const { user } = open();
  await screen.findByRole("button", { name: "Regional reach" });
  await user.click(button("Delete dashboard: Regional reach"));
  await user.click(inDialog("Delete"));
  expect(await within(screen.getByRole("dialog")).findByRole("alert")).toHaveTextContent("The server had an error.");
});
