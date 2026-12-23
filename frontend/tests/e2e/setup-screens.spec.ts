import { expect, test, type Page } from "@playwright/test";

/**
 * B1.4 main flow in a real browser, against the mock API (MSW, mock mode).
 * Screenshots of every state go to test-results/screenshots (at 1440px and 1024px).
 */

const WIDTHS = [1440, 1024] as const;

async function shot(page: Page, width: number, name: string) {
  await page.screenshot({
    path: `test-results/screenshots/${String(width)}-${name}.png`,
    fullPage: true,
  });
}

async function saveCompany(page: Page) {
  await page.getByLabel(/Company name/).fill("Acme Cables");
  await page.getByLabel(/Company website/).fill("acme-cables.example");
  await page.getByRole("button", { name: "Continue" }).click();
  await expect(
    page.getByRole("heading", { level: 1, name: "Connect your database" }),
  ).toBeVisible();
}

async function fillConnection(page: Page) {
  await page.getByLabel(/^Host/).fill("db.acme-cables.example");
  await page.getByLabel(/^Database(?! type)/).fill("analytics");
  await page.getByLabel(/^Username/).fill("readonly_user");
  await page.getByLabel(/^Password/).fill("not-a-real-password");
}

for (const width of WIDTHS) {
  test.describe(`at ${String(width)}px`, () => {
    test.use({ viewport: { width, height: 900 } });

    test("company, then a read-only connection, then onboarding starts", async ({
      page,
    }) => {
      await page.goto("/");
      await expect(
        page.getByRole("heading", { level: 1, name: "Set up your analytics" }),
      ).toBeVisible();
      await shot(page, width, "1-company");

      await page.getByRole("button", { name: "Continue" }).click();
      await expect(page.getByText("Enter your company name.")).toBeVisible();
      await shot(page, width, "1-company-errors");

      await saveCompany(page);
      await expect(
        page.getByText("Acme Cables", { exact: true }),
      ).toBeVisible(); // top bar
      await expect(
        page.getByText("20.204.118.10", { exact: false }),
      ).toBeVisible();
      await shot(page, width, "2-connect");

      await fillConnection(page);
      await page.getByRole("button", { name: "Test and connect" }).click();
      await expect(
        page.getByText("Read-only access confirmed", { exact: true }),
      ).toBeVisible();
      await expect(page.getByText("Found 146 tables")).toBeVisible();
      await shot(page, width, "2-connect-success");

      await expect(
        page.getByRole("heading", { level: 1, name: "Choose your data" }),
      ).toBeVisible();
      await expect(page).toHaveURL("/onboarding/choose-data");
    });

    test("an account that can change data is blocked with fix steps", async ({
      page,
    }) => {
      await page.goto("/?scenario=write-access");
      await saveCompany(page);
      await fillConnection(page);

      await page.getByRole("button", { name: "Test and connect" }).click();

      const block = page.getByRole("alert");
      await expect(
        block.getByText("This account can change data"),
      ).toBeVisible();
      await expect(block).toContainText(
        "This account can: INSERT, UPDATE, DELETE.",
      );
      await expect(block).toContainText(
        "GRANT CONNECT ON DATABASE analytics TO analytics_readonly;",
      );
      await shot(page, width, "2-connect-write-access");
      await expect(page).toHaveURL("/onboarding/connect");
    });

    test("an unreachable server explains what to check", async ({ page }) => {
      await page.goto("/?scenario=unreachable");
      await saveCompany(page);
      await fillConnection(page);

      await page.getByRole("button", { name: "Test and connect" }).click();

      await expect(page.getByRole("alert")).toContainText(
        "We couldn't reach the server.",
      );
      await shot(page, width, "2-connect-unreachable");
    });
  });
}

async function fillFabric(page: Page) {
  await page.getByLabel("Database type").selectOption("fabric");
  await page
    .getByLabel(/^SQL connection string/)
    .fill("abc123.datawarehouse.fabric.microsoft.com");
  await page.getByLabel(/^Warehouse name/).fill("Gold_WH");
  await page
    .getByLabel(/^Tenant ID/)
    .fill("11111111-2222-3333-4444-555555555555");
  await page
    .getByLabel(/^Client ID/)
    .fill("66666666-7777-8888-9999-000000000000");
  await page.getByLabel(/^Client secret/).fill("not-a-real-secret");
}

for (const width of WIDTHS) {
  test.describe(`Fabric at ${String(width)}px`, () => {
    test.use({ viewport: { width, height: 900 } });

    test("fields and guide, then a read-only connection", async ({ page }) => {
      await page.goto("/");
      await saveCompany(page);
      await page.getByLabel("Database type").selectOption("fabric");
      await page
        .getByText("How to create a read-only service principal")
        .click();
      await expect(page.getByText(/Share only the warehouse/)).toBeVisible();
      await shot(page, width, "2-connect-fabric");

      await fillFabric(page);
      await page.getByRole("button", { name: "Test and connect" }).click();
      await expect(
        page.getByText("Read-only access confirmed", { exact: true }),
      ).toBeVisible();
      await expect(page).toHaveURL("/onboarding/choose-data");
    });

    test("a service principal with a workspace role is blocked with Fabric fix steps", async ({
      page,
    }) => {
      await page.goto("/?scenario=write-access");
      await saveCompany(page);
      await fillFabric(page);
      await page.getByRole("button", { name: "Test and connect" }).click();

      const block = page.getByRole("alert");
      await expect(
        block.getByText("This account can change data"),
      ).toBeVisible();
      await expect(block).toContainText("no workspace role");
      await shot(page, width, "2-connect-fabric-write-access");
    });

    test("a sign-in timeout names the service principal and tenant setting", async ({
      page,
    }) => {
      await page.goto("/?scenario=login-timeout");
      await saveCompany(page);
      await fillFabric(page);
      await page.getByRole("button", { name: "Test and connect" }).click();

      await expect(page.getByRole("alert")).toContainText("Sign-in timed out.");
    });
  });
}
