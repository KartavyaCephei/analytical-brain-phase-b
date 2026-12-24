import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { delay, http, HttpResponse } from "msw";
import { afterEach, expect, it } from "vitest";
import { server } from "../../../mocks/server";
import { forgetWatch } from "../../../mocks/watch";
import { WatchPage } from "./WatchPage";

afterEach(forgetWatch);

function open() {
  const seen: string[] = [];
  server.events.on("request:start", ({ request }) => {
    seen.push(request.method + " " + new URL(request.url).pathname.replace("/api", ""));
  });
  const client = new QueryClient();
  render(
    <QueryClientProvider client={client}>
      <WatchPage />
    </QueryClientProvider>,
  );
  return { seen, user: userEvent.setup() };
}
const failed = () => HttpResponse.json({ detail: "internal_error" }, { status: 500 });
const button = (name: string) => screen.getByRole("button", { name });

it("shows the rules while the check runs, then the states", async () => {
  server.use(
    http.post("/api/watch-rules/check", async () => {
      await delay(50);
      return undefined;
    }),
  );
  const { seen } = open();
  expect(await screen.findByRole("heading", { name: "Net sales · East" })).toBeInTheDocument();
  expect(screen.getAllByText("Checking…")).toHaveLength(2);
  expect(await screen.findByText("Triggered")).toBeInTheDocument();
  expect(seen).toEqual(["GET /watch-rules", "POST /watch-rules/check"]);
});

it("saves a new rule, and reads the rules and the check again", async () => {
  const { seen, user } = open();
  await screen.findByText("Triggered");
  await user.click(button("New rule"));
  await user.selectOptions(screen.getByLabelText("Measure"), "Late deliveries");
  await user.type(screen.getByLabelText(/Threshold/), "12");
  await user.click(button("Save rule"));
  expect(await screen.findByText("No data in this period.")).toBeInTheDocument();
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(seen.filter((s) => s === "POST /watch-rules")).toHaveLength(1);
  expect(seen.filter((s) => s === "GET /watch-rules")).toHaveLength(2);
  expect(seen.filter((s) => s === "POST /watch-rules/check")).toHaveLength(2);
});

it("pauses a rule, and deletes one after the question", async () => {
  const { seen, user } = open();
  await screen.findByText("Triggered");
  await user.click(button("Pause Net sales · East"));
  expect(await screen.findByRole("button", { name: "Resume Net sales · East" })).toBeInTheDocument();
  expect(screen.getByText("Paused")).toBeInTheDocument();
  await user.click(button("Delete unavailable rule"));
  await user.click(button("Delete"));
  await waitFor(() => {
    expect(screen.queryByRole("heading", { name: "Not available" })).toBeNull();
  });
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(seen).toContain("PUT /watch-rules/r-1");
  expect(seen).toContain("DELETE /watch-rules/r-3");
});

it("a failed save leaves the form open with the typed values", async () => {
  server.use(http.put("/api/watch-rules/:id", failed));
  const { user } = open();
  await screen.findByText("Triggered");
  await user.click(button("Edit Net sales · East"));
  await user.clear(screen.getByLabelText(/Threshold/));
  await user.type(screen.getByLabelText(/Threshold/), "7");
  await user.click(button("Save rule"));
  expect(await screen.findByRole("alert")).toHaveTextContent("The server had an error.");
  expect(screen.getByRole("dialog")).toBeInTheDocument();
  expect(screen.getByLabelText(/Threshold/)).toHaveValue(7);
});

it("a failed pause says so", async () => {
  server.use(http.put("/api/watch-rules/:id", failed));
  const { user } = open();
  await screen.findByText("Triggered");
  await user.click(button("Pause Net sales · East"));
  expect(await screen.findByRole("alert")).toHaveTextContent("The server had an error.");
});

it("sends a change only once", async () => {
  server.use(
    http.post("/api/watch-rules", async () => {
      await delay(50);
      return undefined;
    }),
  );
  const { seen, user } = open();
  await screen.findByText("Triggered");
  await user.click(button("New rule"));
  await user.type(screen.getByLabelText(/Threshold/), "5");
  await user.dblClick(button("Save rule"));
  await waitFor(() => {
    expect(screen.queryByRole("dialog")).toBeNull();
  });
  expect(seen.filter((s) => s === "POST /watch-rules")).toHaveLength(1);
});

it("offers to load again", async () => {
  server.use(http.get("/api/watch-rules", failed, { once: true }));
  const { user } = open();
  expect(await screen.findByRole("alert")).toHaveTextContent("The watchlist could not be loaded");
  await user.click(button("Try again"));
  expect(await screen.findByRole("heading", { name: "Net sales · East" })).toBeInTheDocument();
});

it("a failed check leaves the rules, without Checking", async () => {
  server.use(http.post("/api/watch-rules/check", failed, { once: true }));
  const { user } = open();
  expect(await screen.findByRole("alert")).toHaveTextContent("The rules could not be checked");
  expect(screen.getByRole("heading", { name: "Net sales · East" })).toBeInTheDocument();
  expect(screen.queryByText("Checking…")).toBeNull();
  await user.click(button("Try again"));
  expect(await screen.findByText("Triggered")).toBeInTheDocument();
});
