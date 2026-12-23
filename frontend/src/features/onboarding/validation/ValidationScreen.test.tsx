import { choose, openChoices } from "../../../test/choose";
import { screen, waitFor, within } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { afterEach, describe, expect, it } from "vitest";
import type { Schemas } from "../../../api/client";
import { errorBody } from "../../../mocks/data";
import { resetMockState } from "../../../mocks/handlers";
import { server } from "../../../mocks/server";
import { resetValidationMocks } from "../../../mocks/validationHandlers";
import { renderApp } from "../../../test/render";

const PATH = "/onboarding/check-numbers";
type User = ReturnType<typeof renderApp>["user"];

afterEach(() => {
  resetValidationMocks();
});

function start(options: { role?: Schemas["UserRole"]; stage?: Schemas["OnboardingStage"] } = {}) {
  resetValidationMocks();
  resetMockState({ stage: options.stage ?? "validating", role: options.role ?? "admin" });
  return renderApp(PATH);
}

async function confirm(user: User, metric: string) {
  await user.click(await screen.findByRole("button", { name: new RegExp(`^Looks right: ${metric}`) }));
  await waitFor(() => {
    expect(screen.getByRole("button", { name: new RegExp(`^Looks right: ${metric}`) })).toBeDisabled();
  });
}

describe("Screen 6 · Check the numbers", () => {
  it("calculates the numbers on load and shows them with no number to type", async () => {
    start();
    expect(await screen.findByRole("heading", { level: 1, name: "Check the numbers" })).toBeInTheDocument();
    await screen.findByText("412,300,000");
    for (const header of ["Metric", "Period", "Our number", "Your check"]) {
      expect(screen.getByRole("columnheader", { name: header })).toBeInTheDocument();
    }
    expect(await screen.findByText("412,300,000")).toBeInTheDocument();
    expect(screen.getByText("4,210,000")).toBeInTheDocument();
    expect(screen.getByText("41,230")).toBeInTheDocument();
    expect(screen.queryByLabelText(/Your number 1/)).not.toBeInTheDocument();
    expect(screen.getAllByText("Waiting for you")).toHaveLength(3);
    expect(screen.getByRole("button", { name: "Publish" })).toBeDisabled();
  });

  it("turns Publish on once three numbers are confirmed, and publishes", async () => {
    const { user } = start();
    await screen.findByText("412,300,000");
    await confirm(user, "Primary Sales Value");
    await confirm(user, "Tertiary Volume");
    expect(screen.getByRole("button", { name: "Publish" })).toBeDisabled();
    await confirm(user, "Active Retailers");
    expect(within(screen.getByRole("table")).getAllByText("Confirmed")).toHaveLength(3);
    await waitFor(() => {
      expect(screen.getByRole("button", { name: "Publish" })).toBeEnabled();
    });
    let published = 0;
    server.use(
      http.post("*/api/onboarding/publish", () => {
        published += 1;
        return HttpResponse.json({ version_id: "9e5b0000-0001-4d00-8000-000000000001", version: "v1", tables: 1, metrics: 1, rules: 1, published_at: "2026-12-17T10:00:00Z" });
      }),
    );
    await user.click(screen.getByRole("button", { name: "Publish" }));
    await waitFor(() => {
      expect(published).toBe(1);
    });
  });

  it("'Not right' flags a number with a reason and the user's number, which blocks publishing until confirmed", async () => {
    const { user } = start();
    await screen.findByText("412,300,000");
    await confirm(user, "Primary Sales Value");
    await confirm(user, "Active Retailers");
    await user.click(screen.getByRole("button", { name: /^Not right: Tertiary Volume/ }));
    await user.type(screen.getByLabelText("What looks wrong? (optional)"), "Includes junk scans");
    await user.type(screen.getByLabelText("Your number (optional)"), "4,080,000");
    await user.click(screen.getByRole("button", { name: "Flag it" }));
    expect(await within(screen.getByRole("table")).findByText("Flagged")).toBeInTheDocument();
    expect(screen.getByText("Includes junk scans")).toBeInTheDocument();
    expect(screen.getByText("Your number: 4,080,000")).toBeInTheDocument();
    expect(screen.getByText(/A flagged number blocks publishing/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Publish" })).toBeDisabled();

    // The answer can be changed: confirming it turns Publish on.
    await confirm(user, "Tertiary Volume");
    await waitFor(() => {
      expect(screen.getByRole("button", { name: "Publish" })).toBeEnabled();
    });
  });

  it("a confirmed number can still be flagged later", async () => {
    const { user } = start();
    await screen.findByText("412,300,000");
    await confirm(user, "Primary Sales Value");
    await user.click(screen.getByRole("button", { name: /^Not right: Primary Sales Value/ }));
    await user.click(screen.getByRole("button", { name: "Flag it" }));
    expect(await within(screen.getByRole("table")).findByText("Flagged")).toBeInTheDocument();
  });

  it("the user can add another metric and month to calculate", async () => {
    const { user } = start();
    await screen.findByText("412,300,000");
    await choose(user, screen.getByLabelText("Add a metric"), "Confirmed Orders");
    const month = screen.getByLabelText("Month");
    const months = within(await openChoices(user, month)).getAllByRole("option");
    await choose(user, month, months[1]?.dataset.value ?? "");
    await user.click(screen.getByRole("button", { name: "Add number" }));
    expect(await screen.findByText("9,800")).toBeInTheDocument();
    expect(screen.getAllByText("Waiting for you")).toHaveLength(4);
  });

  it("shows an error when the numbers cannot be calculated", async () => {
    server.use(http.post("*/api/validation/computed", () => HttpResponse.json(errorBody("unavailable", "x"), { status: 503 })));
    start();
    expect(await screen.findByText("We couldn't calculate your numbers. Try again.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Calculate numbers" })).toBeInTheDocument();
  });

  it("shows a retryable error when the checks cannot be loaded", async () => {
    server.use(http.get("*/api/validation/computed", () => HttpResponse.json(errorBody("unavailable", "x"), { status: 503 })));
    start();
    expect(await screen.findByText("We couldn't load your checks. Check your connection and try again.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Retry" })).toBeInTheDocument();
  });

  it("is read-only for a viewer: no answers can be given", async () => {
    start({ role: "viewer" });
    expect(await screen.findByText("Your role can't answer these checks. Ask your admin or a data owner.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^Looks right/ })).not.toBeInTheDocument();
  });

  it("a data owner can answer checks but cannot publish", async () => {
    const { user } = start({ role: "data_owner" });
    await screen.findByText("412,300,000");
    await confirm(user, "Primary Sales Value");
    expect(screen.getByText("Only an admin can publish.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Publish" })).toBeDisabled();
  });

  it("tells a user who got here too early where to go", async () => {
    start({ stage: "review_3" });
    expect(await screen.findByText("This step opens after you confirm your business logic.")).toBeInTheDocument();
    expect(within(document.body).getByRole("button", { name: "Go to the current step" })).toBeInTheDocument();
  });

  it("is reachable from the stage: / goes to the screen when validating", async () => {
    resetMockState({ stage: "validating" });
    renderApp("/");
    expect(await screen.findByRole("heading", { level: 1, name: "Check the numbers" })).toBeInTheDocument();
    expect(screen.getByTestId("location")).toHaveTextContent(PATH);
  });
});
