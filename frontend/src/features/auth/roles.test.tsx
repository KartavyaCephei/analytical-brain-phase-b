import { screen, waitFor, within } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";
import { errorBody } from "../../mocks/data";
import { resetMockState } from "../../mocks/handlers";
import { server } from "../../mocks/server";
import { renderApp } from "../../test/render";
import { can, type Permission, type Role } from "./permissions";

describe("can(role, permission)", () => {
  it.each<[Role, Permission, boolean]>([
    ["admin", "invite_users", true],
    ["admin", "manage_connection", true],
    ["admin", "edit_company", true],
    ["data_owner", "manage_connection", true],
    ["data_owner", "select_tables", true],
    ["data_owner", "review_tables", true],
    ["data_owner", "edit_company", false],
    ["data_owner", "invite_users", false],
    ["business_reviewer", "edit_company", true],
    ["business_reviewer", "edit_rules", true],
    ["business_reviewer", "manage_connection", false],
    ["business_reviewer", "select_tables", false],
    ["viewer", "view", true],
    ["viewer", "edit_company", false],
    ["viewer", "select_tables", false],
  ])("%s %s -> %s", (role, permission, expected) => {
    expect(can(role, permission)).toBe(expected);
  });
});

describe("Screen 1 by role", () => {
  it.each<Role>(["data_owner", "viewer"])("%s sees company details read-only", async (role) => {
    resetMockState({ role });
    renderApp("/onboarding/company");

    // The info alert, and the hint on the disabled primary button.
    expect(
      await screen.findAllByText("Only an admin or business reviewer can change company details."),
    ).toHaveLength(2);
    expect(screen.getByLabelText(/Company name/)).toBeDisabled();
    expect(screen.getByRole("button", { name: "Continue" })).toBeDisabled();
  });

  it("lets a business reviewer edit", async () => {
    resetMockState({ role: "business_reviewer" });
    renderApp("/onboarding/company");

    expect(await screen.findByLabelText(/Company name/)).toBeEnabled();
    expect(screen.queryByText(/Only an admin/)).not.toBeInTheDocument();
  });

  it("lets a read-only role move on once the step is done", async () => {
    resetMockState({ role: "viewer", stage: "connection" });
    const { user } = renderApp("/onboarding/company");

    // Enabled once the stage has loaded and shows this step is done.
    await waitFor(() => {
      expect(screen.getByRole("button", { name: "Continue" })).toBeEnabled();
    });
    expect(screen.getByLabelText(/Company name/)).toBeDisabled();
    await user.click(screen.getByRole("button", { name: "Continue" }));

    expect(await screen.findByRole("heading", { level: 1, name: "Connect your database" })).toBeInTheDocument();
  });

  it("shows the role message when the backend refuses a save", async () => {
    server.use(
      http.put("*/api/onboarding/company", () =>
        HttpResponse.json(errorBody("forbidden", "Your role cannot do this."), { status: 403 }),
      ),
    );
    const { user } = renderApp("/onboarding/company");
    await user.type(await screen.findByLabelText(/Company name/), "Acme Cables");
    await user.type(screen.getByLabelText(/Company website/), "acme-cables.example");

    await user.click(screen.getByRole("button", { name: "Continue" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("Your role can't do this. Ask your admin.");
    expect(screen.queryByRole("button", { name: "Retry" })).not.toBeInTheDocument();
  });
});

describe("Screen 2 by role", () => {
  it.each<Role>(["business_reviewer", "viewer"])("%s sees the connection read-only", async (role) => {
    resetMockState({ role, stage: "connection" });
    const { user } = renderApp("/onboarding/connect");

    // The info alert, and the hint on the disabled primary button.
    expect(await screen.findAllByText("Only an admin or data owner can connect the database.")).toHaveLength(2);
    expect(screen.getByLabelText(/^Host/)).toBeDisabled();
    expect(screen.getByRole("button", { name: "Test and connect" })).toBeDisabled();

    await user.click(screen.getByRole("button", { name: "Back" }));
    expect(await screen.findByRole("heading", { level: 1, name: "Set up your analytics" })).toBeInTheDocument();
  });

  it("lets a data owner connect", async () => {
    resetMockState({ role: "data_owner", stage: "connection" });
    renderApp("/onboarding/connect");

    expect(await screen.findByLabelText(/^Host/)).toBeEnabled();
    expect(screen.queryByText(/Only an admin/)).not.toBeInTheDocument();
  });

  it("shows the role message when the backend refuses", async () => {
    server.use(
      http.post("*/api/connections", () =>
        HttpResponse.json(errorBody("forbidden", "Your role cannot do this."), { status: 403 }),
      ),
    );
    resetMockState({ stage: "connection" });
    const { user } = renderApp("/onboarding/connect");
    await user.type(await screen.findByLabelText(/^Host/), "db.example.com");
    await user.type(screen.getByLabelText(/^Database(?! type)/), "analytics");
    await user.type(screen.getByLabelText(/^Username/), "readonly_user");
    await user.type(screen.getByLabelText(/^Password/), "secret-password");

    await user.click(screen.getByRole("button", { name: "Test and connect" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("Your role can't do this. Ask your admin.");
  });
});

describe("Screen 3 by role", () => {
  it.each<Role>(["business_reviewer", "viewer"])("%s sees the tables read-only", async (role) => {
    resetMockState({ role, stage: "review_1" });
    renderApp("/onboarding/choose-data");

    // The info alert, and the hint on the disabled primary button.
    expect(await screen.findAllByText("Only an admin or data owner can choose tables.")).toHaveLength(2);
    const table = await screen.findByRole("table");
    for (const box of within(table).getAllByRole("checkbox")) expect(box).toBeDisabled();
    expect(screen.getByRole("button", { name: "Use these tables" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Back" })).toBeEnabled();
  });

  it("lets a data owner choose tables", async () => {
    resetMockState({ role: "data_owner", stage: "review_1" });
    renderApp("/onboarding/choose-data");

    const table = await screen.findByRole("table");
    expect(within(table).getAllByRole("checkbox")[0]).toBeEnabled();
    expect(screen.queryByText(/Only an admin/)).not.toBeInTheDocument();
  });

  it("shows the role message when the backend refuses to submit", async () => {
    server.use(
      http.post("*/api/onboarding/reviews/:n/submit", () =>
        HttpResponse.json(errorBody("forbidden", "Your role cannot do this."), { status: 403 }),
      ),
    );
    resetMockState({ stage: "review_1" });
    const { user } = renderApp("/onboarding/choose-data");
    await screen.findByRole("table");

    await user.click(screen.getByRole("button", { name: "Use these tables" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("Your role can't do this. Ask your admin.");
  });
});
