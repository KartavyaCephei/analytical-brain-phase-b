import { choose, openChoices } from "../../../test/choose";
import { screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import {
  MOCK_EGRESS_IPS,
  mockConnectionBodies,
  type Scenario,
} from "../../../mocks/data";
import { mockState, resetMockState } from "../../../mocks/handlers";
import { renderApp } from "../../../test/render";

const PATH = "/onboarding/connect";

function start(scenario: Scenario = "ok") {
  resetMockState({ stage: "connection", scenario });
  return renderApp(PATH);
}

async function fillPostgres(user: ReturnType<typeof renderApp>["user"]) {
  await user.type(
    await screen.findByLabelText(/^Host/),
    "db.acme-cables.example",
  );
  await user.type(screen.getByLabelText(/^Database(?! type)/), "analytics");
  await user.type(screen.getByLabelText(/^Username/), "readonly_user");
  await user.type(screen.getByLabelText(/^Password/), "not-a-real-password");
}

async function testAndConnect(user: ReturnType<typeof renderApp>["user"]) {
  await fillPostgres(user);
  await user.click(screen.getByRole("button", { name: "Test and connect" }));
}

describe("Screen 2 · Connect your database", () => {
  it("shows the safety promise, our IP addresses and the setup guide before any test", async () => {
    start();

    expect(
      await screen.findByRole("heading", {
        level: 1,
        name: "Connect your database",
      }),
    ).toBeInTheDocument();
    expect(
      screen.getByText("We only ever read your data. We never change it."),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/Your password is encrypted and never shown again/),
    ).toBeInTheDocument();
    for (const ip of MOCK_EGRESS_IPS) {
      expect(await screen.findByText(ip, { exact: false })).toBeInTheDocument();
    }
    expect(
      screen.getByRole("button", { name: "Copy IP addresses" }),
    ).toBeInTheDocument();
    expect(
      screen.getByText("Read-only setup guide for PostgreSQL"),
    ).toBeInTheDocument();
    expect(screen.getByLabelText(/^Port/)).toHaveValue("5432");
  });

  it("offers PostgreSQL and Microsoft Fabric; SQL Server is marked coming soon", async () => {
    const { user } = start();

    const type = await screen.findByLabelText("Database type");
    expect(type).toHaveAttribute("data-value", "postgres");
    const list = await openChoices(user, type);
    expect(
      within(list).getByRole("option", { name: "Microsoft Fabric" }),
    ).toBeEnabled();
    expect(
      within(list).getByRole("option", { name: /SQL Server.*coming soon/ }),
    ).toHaveAttribute("aria-disabled", "true");
  });

  it("asking a colleague is shown but not available yet", async () => {
    start();

    const ask = await screen.findByRole("button", {
      name: "Ask a colleague from IT",
    });
    expect(ask).toBeDisabled();
    expect(ask).toHaveAccessibleDescription(/Coming soon/);
  });

  it("explains missing fields next to them", async () => {
    const { user } = start();

    await user.click(
      await screen.findByRole("button", { name: "Test and connect" }),
    );

    expect(screen.getByLabelText(/^Host/)).toHaveAccessibleDescription(
      /Enter the server address/,
    );
    expect(
      screen.getByLabelText(/^Database(?! type)/),
    ).toHaveAccessibleDescription(/Enter the database name/);
    expect(screen.getByLabelText(/^Username/)).toHaveAccessibleDescription(
      /Enter the username/,
    );
    expect(screen.getByLabelText(/^Password/)).toHaveAccessibleDescription(
      /Enter the password/,
    );
    expect(mockState.connections.size).toBe(0);
  });

  it("the password can be shown and hidden", async () => {
    const { user } = start();

    const password = await screen.findByLabelText(/^Password/);
    expect(password).toHaveAttribute("type", "password");
    await user.click(screen.getByRole("button", { name: "Show password" }));
    expect(password).toHaveAttribute("type", "text");
    await user.click(screen.getByRole("button", { name: "Hide password" }));
    expect(password).toHaveAttribute("type", "password");
  });

  it("read-only access: shows the checklist, starts onboarding and continues", async () => {
    const { user } = start();

    await testAndConnect(user);

    const checklist = await screen.findByRole("list", {
      name: "Connection checks",
    });
    for (const item of [
      "Reached the server",
      "Signed in",
      "Read-only access confirmed",
      "Found 146 tables",
    ]) {
      expect(
        within(checklist).getByText(item, { exact: false }),
      ).toBeInTheDocument();
    }
    expect(
      await screen.findByRole("heading", {
        level: 1,
        name: "Choose your data",
      }),
    ).toBeInTheDocument();
    expect(mockState.stage).toBe("review_1"); // onboarding started
  });

  it("write access found: blocks, lists what the account can do and how to fix it", async () => {
    const { user } = start("write-access");

    await testAndConnect(user);

    const block = await screen.findByRole("alert");
    expect(
      within(block).getByText("This account can change data"),
    ).toBeInTheDocument();
    expect(block).toHaveTextContent(
      "For your safety, we only connect with read-only accounts.",
    );
    expect(block).toHaveTextContent(
      "This account can: INSERT, UPDATE, DELETE.",
    );
    expect(
      within(block).getByText(/GRANT CONNECT ON DATABASE analytics TO/),
    ).toBeInTheDocument();
    expect(
      within(block).getByRole("button", { name: "Copy script" }),
    ).toBeInTheDocument();
    expect(
      within(block).getByRole("button", {
        name: "Send these steps to my IT team",
      }),
    ).toBeDisabled();
    expect(
      screen.queryByRole("heading", { name: "Choose your data" }),
    ).not.toBeInTheDocument();
    expect(mockState.stage).toBe("connection"); // never started
  });

  it.each([
    [
      "unreachable",
      "We couldn't reach the server. Check the host and port, and that our IP address is allowed.",
    ],
    ["wrong-login", "The username or password is wrong."],
    [
      "no-tables",
      "This account can't see any tables. Ask your IT team to grant read access.",
    ],
    [
      "check-unavailable",
      "The check could not run just now. Please try again in a minute.",
    ],
  ] as const)(
    "%s: says what happened and what to do",
    async (scenario, message) => {
      const { user } = start(scenario);

      await testAndConnect(user);

      expect(await screen.findByRole("alert")).toHaveTextContent(message);
      expect(mockState.stage).toBe("connection");
    },
  );

  it("an unreachable server repeats our IP addresses in the error", async () => {
    const { user } = start("unreachable");

    await testAndConnect(user);

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent(MOCK_EGRESS_IPS[0] ?? "");
  });

  it("after fixing the details, testing again can succeed", async () => {
    const { user } = start("wrong-login");
    await testAndConnect(user);
    await screen.findByRole("alert");

    mockState.scenario = "ok";
    await user.click(screen.getByRole("button", { name: "Test and connect" }));

    expect(
      await screen.findByRole("heading", {
        level: 1,
        name: "Choose your data",
      }),
    ).toBeInTheDocument();
  });

  describe("Microsoft Fabric", () => {
    const GUID_A = "11111111-2222-3333-4444-555555555555";
    const GUID_B = "66666666-7777-8888-9999-000000000000";

    async function chooseFabric(user: ReturnType<typeof renderApp>["user"]) {
      await choose(user, await screen.findByLabelText("Database type"),
        "fabric",
      );
    }

    async function fillFabric(user: ReturnType<typeof renderApp>["user"]) {
      await user.type(
        screen.getByLabelText(/^SQL connection string/),
        "abc123.datawarehouse.fabric.microsoft.com",
      );
      await user.type(screen.getByLabelText(/^Warehouse name/), "Gold_WH");
      await user.type(screen.getByLabelText(/^Tenant ID/), GUID_A);
      await user.type(screen.getByLabelText(/^Client ID/), GUID_B);
      await user.type(
        screen.getByLabelText(/^Client secret/),
        "not-a-real-secret",
      );
    }

    async function connectFabric(user: ReturnType<typeof renderApp>["user"]) {
      await chooseFabric(user);
      await fillFabric(user);
      await user.click(
        screen.getByRole("button", { name: "Test and connect" }),
      );
    }

    it("shows the Fabric fields and hides the PostgreSQL ones, and back again", async () => {
      const { user } = start();
      await chooseFabric(user);

      for (const label of [
        /^SQL connection string/,
        /^Warehouse name/,
        /^Tenant ID/,
        /^Client ID/,
        /^Client secret/,
      ]) {
        expect(screen.getByLabelText(label)).toBeInTheDocument();
      }
      expect(screen.queryByLabelText(/^Host/)).not.toBeInTheDocument();
      expect(screen.queryByLabelText(/^Port/)).not.toBeInTheDocument();
      expect(screen.queryByLabelText(/^Username/)).not.toBeInTheDocument();
      expect(screen.getByLabelText(/^Client secret/)).toHaveAttribute(
        "type",
        "password",
      );
      expect(
        screen.getByText(
          /Your client secret is encrypted and never shown again/,
        ),
      ).toBeInTheDocument();

      await choose(user, screen.getByLabelText("Database type"),
        "postgres",
      );
      expect(screen.getByLabelText(/^Host/)).toBeInTheDocument();
      expect(screen.queryByLabelText(/^Tenant ID/)).not.toBeInTheDocument();
    });

    it("the service principal guide opens and explains the read-only set-up", async () => {
      const { user } = start();
      await chooseFabric(user);

      const guide = screen.getByText(
        "How to create a read-only service principal",
      );
      await user.click(guide);
      const body = guide.closest("details");
      expect(body).toHaveTextContent(/Share only the warehouse/);
      expect(body).toHaveTextContent(/no workspace role/i);
      expect(body).toHaveTextContent(/service principals/i);
    });

    it("explains missing fields next to them and sends nothing", async () => {
      const { user } = start();
      await chooseFabric(user);
      await user.click(
        screen.getByRole("button", { name: "Test and connect" }),
      );

      expect(
        screen.getByLabelText(/^SQL connection string/),
      ).toHaveAccessibleDescription(/Enter the SQL connection string/);
      expect(
        screen.getByLabelText(/^Warehouse name/),
      ).toHaveAccessibleDescription(/Enter the warehouse name/);
      expect(screen.getByLabelText(/^Tenant ID/)).toHaveAccessibleDescription(
        /Enter the tenant ID/,
      );
      expect(screen.getByLabelText(/^Client ID/)).toHaveAccessibleDescription(
        /Enter the client ID/,
      );
      expect(
        screen.getByLabelText(/^Client secret/),
      ).toHaveAccessibleDescription(/Enter the client secret/);
      expect(mockState.connections.size).toBe(0);
    });

    it("sends the Fabric details in the agreed shape and connects", async () => {
      const { user } = start();
      await connectFabric(user);

      expect(
        await screen.findByRole("heading", {
          level: 1,
          name: "Choose your data",
        }),
      ).toBeInTheDocument();
      const [saved] = [...mockState.connections.values()];
      expect(saved).toMatchObject({
        engine: "fabric",
        host: "abc123.datawarehouse.fabric.microsoft.com",
        port: 1433,
        database_name: "Gold_WH",
        user_name: GUID_B,
      });
      expect(JSON.stringify(saved)).not.toContain("not-a-real-secret");
      expect(mockConnectionBodies.at(-1)).toMatchObject({
        extra_secrets: {
          tenant_id: GUID_A,
          client_secret: "not-a-real-secret",
        },
      });
      expect(mockState.stage).toBe("review_1");
    });

    it("write access: says to remove the workspace role and share only the warehouse", async () => {
      const { user } = start("write-access");
      await connectFabric(user);

      const block = await screen.findByRole("alert");
      expect(
        within(block).getByText("This account can change data"),
      ).toBeInTheDocument();
      expect(block).toHaveTextContent(/no workspace role/i);
      expect(block).toHaveTextContent(/Admin, Member or Contributor/);
      expect(block).toHaveTextContent(/Share only the warehouse/);
      expect(block).not.toHaveTextContent("GRANT CONNECT ON DATABASE");
      expect(
        within(block).getByRole("button", {
          name: "Send these steps to my IT team",
        }),
      ).toBeDisabled();
      expect(mockState.stage).toBe("connection");
    });

    it("login timeout: tells them to check the service principal and the tenant setting", async () => {
      const { user } = start("login-timeout");
      await connectFabric(user);

      expect(await screen.findByRole("alert")).toHaveTextContent(
        "Sign-in timed out. Check the service principal and that the tenant setting for service principals is on.",
      );
      expect(mockState.stage).toBe("connection");
    });

    it("a wrong login names the Fabric details", async () => {
      const { user } = start("wrong-login");
      await connectFabric(user);

      expect(await screen.findByRole("alert")).toHaveTextContent(
        "The tenant ID, client ID or client secret is wrong.",
      );
    });
  });
});
