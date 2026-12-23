import { screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { MOCK_INVITE_TOKEN } from "../../mocks/data";
import { resetMockState } from "../../mocks/handlers";
import { server } from "../../mocks/server";
import { useAuth } from "../../state/auth";
import { renderApp } from "../../test/render";

const location = () => screen.getByTestId("location").textContent;
const INVITE_PATH = `/invite/${MOCK_INVITE_TOKEN}`;

async function choose(user: ReturnType<typeof renderApp>["user"], password: string, confirm: string) {
  await user.type(await screen.findByLabelText(/^New password/), password);
  await user.type(screen.getByLabelText(/^Confirm password/), confirm);
  await user.click(screen.getByRole("button", { name: "Set password and continue" }));
}

describe("Accept an invite", () => {
  it("takes the token out of the address bar", async () => {
    renderApp(INVITE_PATH);

    expect(await screen.findByRole("heading", { level: 1, name: "Set your password" })).toBeInTheDocument();
    expect(location()).toBe("/invite");
    expect(document.body.textContent).not.toContain(MOCK_INVITE_TOKEN);
  });

  it("checks the password rules next to the fields", async () => {
    const { user } = renderApp(INVITE_PATH);

    await choose(user, "short", "short");
    expect(screen.getByLabelText(/^New password/)).toHaveAccessibleDescription(/Use at least 10 characters\./);

    await user.clear(screen.getByLabelText(/^New password/));
    await user.clear(screen.getByLabelText(/^Confirm password/));
    await choose(user, "long-enough-password", "long-enough-passw0rd");
    expect(screen.getByLabelText(/^Confirm password/)).toHaveAccessibleDescription("The passwords don't match.");
    expect(useAuth.getState().token).toBeNull();
  });

  it("signs the colleague in and opens onboarding, sending the token only in the body", async () => {
    resetMockState({ scenario: "signed-out" });
    const bodies: string[] = [];
    const urls: string[] = [];
    server.events.on("request:start", ({ request }) => {
      urls.push(request.url);
      if (request.method === "POST") void request.clone().text().then((text) => bodies.push(text));
    });
    const { user } = renderApp(INVITE_PATH);

    await choose(user, "long-enough-password", "long-enough-password");

    expect(await screen.findByRole("heading", { level: 1, name: "Set up your analytics" })).toBeInTheDocument();
    expect(useAuth.getState().token).toMatch(/^mock-token-/);
    expect(bodies.some((b) => b.includes(MOCK_INVITE_TOKEN))).toBe(true);
    expect(urls.some((u) => u.includes(MOCK_INVITE_TOKEN))).toBe(false);
  });

  it("explains an expired or used link", async () => {
    resetMockState({ inviteUsed: true });
    const { user } = renderApp(INVITE_PATH);

    await choose(user, "long-enough-password", "long-enough-password");

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "This invite link has expired or was already used. Ask your admin to send a new one.",
    );
  });

  it("asks to open the link again when the page was reloaded without it", async () => {
    renderApp("/invite");

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Open the invite link from your email again.",
    );
    expect(screen.queryByRole("button", { name: "Set password and continue" })).not.toBeInTheDocument();
  });
});
