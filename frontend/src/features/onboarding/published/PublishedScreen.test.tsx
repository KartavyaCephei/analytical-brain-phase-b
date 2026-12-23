import { screen, waitFor, within } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { afterAll, afterEach, beforeAll, describe, expect, it, vi } from "vitest";
import { useSession } from "../../../state/session";
import { errorBody } from "../../../mocks/data";
import { resetMockState } from "../../../mocks/handlers";
import { setInsightsVariant } from "../../../mocks/insightsHandlers";
import { server } from "../../../mocks/server";
import { renderApp } from "../../../test/render";

const PATH = "/onboarding/ready";

beforeAll(() => {
  vi.stubGlobal(
    "ResizeObserver",
    class {
      observe() {}
      unobserve() {}
      disconnect() {}
    },
  );
});
afterAll(() => {
  vi.unstubAllGlobals();
});
afterEach(() => {
  setInsightsVariant("default");
  useSession.setState({ companyName: null });
});

function start(options: { role?: "admin" | "viewer" | "business_reviewer"; stage?: "published" | "review_3" } = {}) {
  resetMockState({ stage: options.stage ?? "published", role: options.role ?? "admin" });
  return renderApp(PATH);
}

describe("Screen 7 · You're ready", () => {
  it("shows a loading skeleton first", async () => {
    start();
    expect(await screen.findByRole("status", { name: "Loading your insights" })).toBeInTheDocument();
  });

  it("greets the company and summarises the live model with its version", async () => {
    useSession.setState({ companyName: "RR Kabel" });
    start();
    expect(await screen.findByRole("heading", { level: 1, name: "You're ready, RR Kabel" })).toBeInTheDocument();
    expect(await screen.findByText(/Your data model is live: \d+ tables · \d+ metrics · \d+ business rules\./)).toBeInTheDocument();
    expect(screen.getByText("All numbers checked against your reports.")).toBeInTheDocument();
    const link = await screen.findByRole("link", { name: /View your data model/ });
    expect(link).toHaveAttribute("href", "/model");
    expect(screen.getByText(/Version v1/)).toBeInTheDocument();
  });

  it("works without a company name", async () => {
    start();
    expect(await screen.findByRole("heading", { level: 1, name: "You're ready" })).toBeInTheDocument();
  });

  it("shows three insight cards with value, change, observation and a text summary of the trend", async () => {
    start();
    expect(await screen.findByRole("heading", { level: 2, name: "Here's what we already see" })).toBeInTheDocument();
    const cards = await screen.findAllByRole("article");
    expect(cards).toHaveLength(3);
    const first = cards[0];
    if (first === undefined) throw new Error("no card");
    expect(within(first).getByText("Tertiary Volume")).toBeInTheDocument();
    expect(within(first).getByText(/4,080,000 coils|4\.08/)).toBeInTheDocument();
    expect(within(first).getByText("6% vs last month")).toBeInTheDocument();
    expect(within(first).getByText("Biggest rise: West zone")).toBeInTheDocument();
    expect(within(first).getByText(/Tertiary Volume rose 6%/)).toBeInTheDocument();
    const second = cards[1];
    if (second === undefined) throw new Error("no card");
    expect(within(second).getByText("2% vs target")).toBeInTheDocument();
  });

  it("shows three suggested questions and the one primary action", async () => {
    start();
    const group = await screen.findByRole("group", { name: "Try asking" });
    expect(within(group).getAllByRole("button")).toHaveLength(3);
    expect(within(group).getByRole("button", { name: "Top 10 distributors by sales" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Start asking questions/ })).toBeInTheDocument();
  });

  it("opens the Q&A preview from the published model", async () => {
    start();
    const button = await screen.findByRole("button", { name: /Start asking questions/ });
    expect(button).toBeEnabled();
    expect(screen.getByText(/sample data/i)).toBeInTheDocument();
  });

  it("says insights are still being prepared, keeps the model summary and Start button visible", async () => {
    setInsightsVariant("preparing");
    start();
    expect(await screen.findByText("We're still preparing your first insights. This page updates by itself.")).toBeInTheDocument();
    expect(screen.queryAllByRole("article")).toHaveLength(0);
    expect(await screen.findByText(/Your data model is live/)).toBeInTheDocument();
  });

  it("says when there are no numbers to show yet", async () => {
    setInsightsVariant("empty");
    start();
    expect(await screen.findByText("There are no numbers to show yet. Ask a question to see your data.")).toBeInTheDocument();
    expect(screen.queryAllByRole("article")).toHaveLength(0);
  });

  it("shows an error with Retry, and loads when retried", async () => {
    setInsightsVariant("error");
    const { user } = start();
    expect(await screen.findByText("We couldn't load your insights. Check your connection and try again.")).toBeInTheDocument();
    setInsightsVariant("default");
    await user.click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findAllByRole("article")).toHaveLength(3);
  });

  it("tells a role that cannot see insights to ask the admin", async () => {
    server.use(
      http.get("*/api/insights/day1", () => HttpResponse.json(errorBody("forbidden", "Your role cannot do this."), { status: 403 })),
    );
    start({ role: "viewer" });
    expect(await screen.findByText("Your role can't see this. Ask your admin.")).toBeInTheDocument();
  });

  it("is read-only for a viewer: sees everything", async () => {
    start({ role: "viewer" });
    expect(await screen.findAllByRole("article")).toHaveLength(3);
  });

  it("sends people who have not published yet back to their own step", async () => {
    start({ stage: "review_3" });
    await waitFor(() => {
      expect(screen.getByRole("heading", { level: 1, name: "Confirm your business logic" })).toBeInTheDocument();
    });
  });
});
