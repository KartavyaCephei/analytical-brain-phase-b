import { screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { MOCK_DEV_EMAIL, MOCK_EMAIL, MOCK_PASSWORD } from "../../mocks/data";
import { expireMockSessions, mockState, resetMockState } from "../../mocks/handlers";
import { server } from "../../mocks/server";
import { useAuth } from "../../state/auth";
import { renderApp } from "../../test/render";

const location = () => screen.getByTestId("location").textContent;

async function signInAt(path: string) {
  resetMockState({ scenario: "signed-out" });
  const view = renderApp(path);
  await view.user.type(await screen.findByLabelText(/^Email/), MOCK_EMAIL);
  await view.user.type(screen.getByLabelText(/^Password/), MOCK_PASSWORD);
  await view.user.click(screen.getByRole("button", { name: "Sign in" }));
  return view;
}

describe("Signed-in session", () => {
  it("sends the token with every request once signed in", async () => {
    const auth: (string | null)[] = [];
    server.events.on("request:start", ({ request }) => {
      if (!request.url.includes("/auth/")) auth.push(request.headers.get("Authorization"));
    });

    await signInAt("/onboarding/company");
    expect(await screen.findByRole("heading", { level: 1, name: "Set up your analytics" })).toBeInTheDocument();

    const token = useAuth.getState().token;
    expect(token).not.toBeNull();
    // The screen's own requests (onboarding status) start once it is shown.
    await waitFor(() => {
      expect(auth.slice(auth.lastIndexOf(null) + 1).length).toBeGreaterThan(0);
    });
    const afterSignIn = auth.slice(auth.lastIndexOf(null) + 1);
    expect(afterSignIn.every((h) => h === `Bearer ${String(token)}`)).toBe(true);
  });

  it("works without a token when the backend has no sign-in (local stub mode)", async () => {
    renderApp("/");

    expect(await screen.findByRole("heading", { level: 1, name: "Set up your analytics" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Account menu/ })).toHaveTextContent(MOCK_DEV_EMAIL);
  });

  it("asks to sign in again in a modal when the session expires, then carries on in place", async () => {
    const { user } = await signInAt("/onboarding/company");
    await user.type(await screen.findByLabelText(/Company name/), "Acme Cables");
    await user.type(screen.getByLabelText(/Company website/), "acme-cables.example");
    const oldToken = useAuth.getState().token;

    expireMockSessions();
    await user.click(screen.getByRole("button", { name: "Continue" }));

    const dialog = await screen.findByRole("dialog", { name: "Your session has expired" });
    expect(within(dialog).getByText(MOCK_EMAIL, { exact: false })).toBeInTheDocument();
    expect(location()).toBe("/onboarding/company");
    expect(within(dialog).getByLabelText(/^Password/)).toHaveFocus();

    await user.type(within(dialog).getByLabelText(/^Password/), "wrong-password");
    await user.click(within(dialog).getByRole("button", { name: "Sign in" }));
    expect(await within(dialog).findByRole("alert")).toHaveTextContent("That email and password don't match.");

    await user.clear(within(dialog).getByLabelText(/^Password/));
    await user.type(within(dialog).getByLabelText(/^Password/), MOCK_PASSWORD);
    await user.click(within(dialog).getByRole("button", { name: "Sign in" }));

    // The save that hit the expired session is sent again, so the user moves on as normal.
    expect(await screen.findByRole("heading", { level: 1, name: "Connect your database" })).toBeInTheDocument();
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(useAuth.getState().token).not.toBe(oldToken);
    expect(mockState.stage).toBe("connection");
  });

  it("opens the modal on start when a saved token has expired", async () => {
    const { user, unmount } = await signInAt("/onboarding/company");
    await screen.findByRole("heading", { level: 1, name: "Set up your analytics" });
    unmount();
    expireMockSessions();

    renderApp("/onboarding/company");
    const dialog = await screen.findByRole("dialog", { name: "Your session has expired" });
    await user.type(within(dialog).getByLabelText(/^Email/), MOCK_EMAIL);
    await user.type(within(dialog).getByLabelText(/^Password/), MOCK_PASSWORD);
    await user.click(within(dialog).getByRole("button", { name: "Sign in" }));

    expect(await screen.findByRole("heading", { level: 1, name: "Set up your analytics" })).toBeInTheDocument();
  });

  it("signs out from the user menu", async () => {
    const { user } = await signInAt("/onboarding/company");
    await screen.findByRole("heading", { level: 1, name: "Set up your analytics" });
    const loggedOut: string[] = [];
    server.events.on("request:start", ({ request }) => {
      if (request.url.endsWith("/auth/logout")) loggedOut.push(request.method);
    });

    await user.click(screen.getByRole("button", { name: /Account menu/ }));
    await user.click(screen.getByRole("menuitem", { name: "Sign out" }));

    expect(await screen.findByRole("heading", { level: 1, name: "Sign in" })).toBeInTheDocument();
    expect(location()).toBe("/sign-in");
    expect(loggedOut).toEqual(["POST"]);
    expect(useAuth.getState().token).toBeNull();
    expect(window.sessionStorage.getItem("onboarding.access_token")).toBeNull();
  });

  it("has a user menu that works from the keyboard", async () => {
    const { user } = await signInAt("/onboarding/company");
    await screen.findByRole("heading", { level: 1, name: "Set up your analytics" });
    const button = screen.getByRole("button", { name: /Account menu/ });
    expect(button).toHaveTextContent(MOCK_EMAIL);
    expect(button).toHaveAttribute("aria-expanded", "false");

    button.focus();
    await user.keyboard("{Enter}");
    const menu = screen.getByRole("menu");
    expect(button).toHaveAttribute("aria-expanded", "true");
    const invite = within(menu).getByRole("menuitem", { name: "Invite a colleague" });
    expect(invite).toHaveFocus();
    expect(invite).toHaveAttribute("aria-disabled", "true");
    expect(invite).toHaveAccessibleDescription("Coming soon");
    expect(within(menu).getByText("Admin")).toBeInTheDocument();

    await user.keyboard("{ArrowDown}");
    expect(within(menu).getByRole("menuitem", { name: "Sign out" })).toHaveFocus();
    await user.keyboard("{ArrowDown}");
    expect(invite).toHaveFocus();
    await user.keyboard("{ArrowUp}");
    expect(within(menu).getByRole("menuitem", { name: "Sign out" })).toHaveFocus();

    // The disabled item does nothing.
    await user.click(invite);
    expect(screen.getByRole("menu")).toBeInTheDocument();

    await user.keyboard("{Escape}");
    expect(screen.queryByRole("menu")).not.toBeInTheDocument();
    expect(button).toHaveFocus();

    await user.keyboard("{ArrowDown}");
    expect(screen.getByRole("menuitem", { name: "Invite a colleague" })).toHaveFocus();
    await user.keyboard("{ArrowDown}{Enter}");
    expect(await screen.findByRole("heading", { level: 1, name: "Sign in" })).toBeInTheDocument();
  });

  it("goes to the sign-in page when a request says nobody is signed in", async () => {
    resetMockState({ stage: "review_1" });
    renderApp("/onboarding/choose-data");
    await screen.findByRole("heading", { level: 1, name: "Choose your data" });

    mockState.scenario = "signed-out";
    // Any request now answers 401 not_signed_in (e.g. the backend switched to real sign-in).
    const tick = (await screen.findAllByRole("checkbox"))[1];
    if (tick === undefined) throw new Error("no checkbox");
    tick.click();

    await waitFor(() => {
      expect(location()).toBe("/sign-in?next=%2Fonboarding%2Fchoose-data");
    });
  });
});
