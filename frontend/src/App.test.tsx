import { screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { resetMockState } from "./mocks/handlers";
import { renderApp } from "./test/render";

describe("App", () => {
  it("opens Screen 1 for a new client", async () => {
    renderApp("/");

    expect(
      await screen.findByRole("heading", { level: 1, name: "Set up your analytics" }),
    ).toBeInTheDocument();
  });

  it("opens Screen 2 when the company is saved", async () => {
    resetMockState({ stage: "connection" });

    renderApp("/");

    expect(
      await screen.findByRole("heading", { level: 1, name: "Connect your database" }),
    ).toBeInTheDocument();
  });

  it("opens Choose your data once Review 1 is waiting", async () => {
    resetMockState({ stage: "review_1" });

    renderApp("/");

    expect(await screen.findByRole("heading", { level: 1, name: "Choose your data" })).toBeInTheDocument();
  });

  it("opens the Working screen once Review 1 is submitted", async () => {
    resetMockState({ stage: "understanding" });

    renderApp("/");

    expect(
      await screen.findByRole("heading", { level: 1, name: "We're analysing your data" }),
    ).toBeInTheDocument();
  });

  it("opens Check our understanding once Review 2 is waiting", async () => {
    resetMockState({ stage: "review_2" });

    renderApp("/");

    expect(
      await screen.findByRole("heading", { level: 1, name: "Check our understanding" }),
    ).toBeInTheDocument();
  });

  it("opens the Working screen once Review 2 is submitted", async () => {
    resetMockState({ stage: "modeling" });

    renderApp("/");

    expect(
      await screen.findByRole("heading", { level: 1, name: "We're analysing your data" }),
    ).toBeInTheDocument();
  });

  it("opens Confirm your business logic once Review 3 is waiting", async () => {
    resetMockState({ stage: "review_3" });

    renderApp("/");

    expect(
      await screen.findByRole("heading", { level: 1, name: "Confirm your business logic" }),
    ).toBeInTheDocument();
  });

  it("explains when the client account does not exist", async () => {
    resetMockState({ tenantExists: false });

    renderApp("/");

    expect(
      await screen.findByRole("heading", { level: 1, name: "Your account isn't set up yet" }),
    ).toBeInTheDocument();
  });

  it("shows a not-found message for an unknown page", async () => {
    renderApp("/does-not-exist");

    expect(await screen.findByRole("heading", { level: 1, name: "Page not found" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Go to onboarding" })).toHaveAttribute("href", "/");
  });

  it("shows the seven steps, marking done and current ones", async () => {
    resetMockState({ stage: "connection" });

    renderApp("/onboarding/connect");

    const steps = await screen.findByRole("navigation", { name: "Onboarding steps" });
    for (const name of [
      "Company",
      "Connect",
      "Choose data",
      "Check our understanding",
      "Confirm business logic",
      "Check numbers",
      "Ready",
    ]) {
      expect(within(steps).getByText(name)).toBeInTheDocument();
    }
    expect(await within(steps).findByRole("link", { name: /Company.*done/ })).toHaveAttribute(
      "href",
      "/onboarding/company",
    );
    expect(within(steps).getByText("Connect").closest("[aria-current]")).toHaveAttribute(
      "aria-current",
      "step",
    );
    expect(within(steps).queryByRole("link", { name: /Choose data/ })).not.toBeInTheDocument();
  });
});
