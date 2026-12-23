import { screen, waitFor } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { MOCK_EMAIL, MOCK_PASSWORD } from "../../mocks/data";
import { mockState, resetMockState } from "../../mocks/handlers";
import { useAuth } from "../../state/auth";
import { renderApp } from "../../test/render";
import { safeNextPath } from "./safeNextPath";

const location = () => screen.getByTestId("location").textContent;

async function signIn(user: ReturnType<typeof renderApp>["user"], email: string, password: string) {
  await user.type(await screen.findByLabelText(/^Email/), email);
  await user.type(screen.getByLabelText(/^Password/), password);
  await user.click(screen.getByRole("button", { name: "Sign in" }));
}

describe("Sign-in page", () => {
  it("sends a signed-out visitor to sign in, then back to where they were going", async () => {
    resetMockState({ scenario: "signed-out", stage: "connection" });
    const { user } = renderApp("/onboarding/connect");

    expect(await screen.findByRole("heading", { level: 1, name: "Sign in" })).toBeInTheDocument();
    expect(location()).toBe("/sign-in?next=%2Fonboarding%2Fconnect");

    await signIn(user, MOCK_EMAIL, MOCK_PASSWORD);

    expect(await screen.findByRole("heading", { level: 1, name: "Connect your database" })).toBeInTheDocument();
    expect(location()).toBe("/onboarding/connect");
    expect(useAuth.getState().token).toMatch(/^mock-token-/);
    // The token is kept for this browser session only.
    expect(window.sessionStorage.getItem("onboarding.access_token")).toBe(useAuth.getState().token);
    expect(window.localStorage.length).toBe(0);
  });

  it("opens onboarding when there is nowhere to go back to", async () => {
    resetMockState({ scenario: "signed-out" });
    const { user } = renderApp("/sign-in");

    await signIn(user, MOCK_EMAIL, MOCK_PASSWORD);

    expect(await screen.findByRole("heading", { level: 1, name: "Set up your analytics" })).toBeInTheDocument();
  });

  it("gives one message for a wrong email or a wrong password", async () => {
    resetMockState({ scenario: "signed-out" });
    const { user } = renderApp("/sign-in");

    await signIn(user, MOCK_EMAIL, "not-the-password");
    expect(await screen.findByRole("alert")).toHaveTextContent("That email and password don't match.");

    await user.clear(screen.getByLabelText(/^Email/));
    await user.clear(screen.getByLabelText(/^Password/));
    await signIn(user, "nobody@example.com", MOCK_PASSWORD);
    expect(await screen.findByRole("alert")).toHaveTextContent("That email and password don't match.");
    expect(useAuth.getState().token).toBeNull();
    expect(location()).toBe("/sign-in");
  });

  it("asks for both fields before sending", async () => {
    resetMockState({ scenario: "signed-out" });
    const { user } = renderApp("/sign-in");

    await user.click(await screen.findByRole("button", { name: "Sign in" }));

    expect(screen.getByLabelText(/^Email/)).toHaveAccessibleDescription("Enter your email.");
    expect(screen.getByLabelText(/^Password/)).toHaveAccessibleDescription("Enter your password.");
  });

  it("says when sign-in is not available", async () => {
    resetMockState({ scenario: "auth-unavailable" });
    const { user } = renderApp("/sign-in");

    await signIn(user, MOCK_EMAIL, MOCK_PASSWORD);

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Sign-in isn't available right now. Try again later.",
    );
  });

  it("never follows a next address to another site", async () => {
    resetMockState({ scenario: "signed-out" });
    const { user } = renderApp("/sign-in?next=%2F%2Fevil.example%2Fphish");

    await signIn(user, MOCK_EMAIL, MOCK_PASSWORD);

    await waitFor(() => {
      expect(location()).toBe("/onboarding/company");
    });
    expect(mockState.sessions.size).toBe(1);
  });
});

describe("safeNextPath", () => {
  it.each([
    [null, "/"],
    ["", "/"],
    ["/onboarding/connect", "/onboarding/connect"],
    ["/onboarding/choose-data?view=all#top", "/onboarding/choose-data?view=all#top"],
    ["//evil.example", "/"],
    ["/\\evil.example", "/"],
    ["/\t/evil.example", "/"],
    ["https://evil.example/onboarding", "/"],
    ["javascript:alert(1)", "/"],
    ["onboarding/connect", "/"],
    ["/sign-in?next=/x", "/"],
  ])("%s -> %s", (raw, expected) => {
    expect(safeNextPath(raw)).toBe(expected);
  });
});
