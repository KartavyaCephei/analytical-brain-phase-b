import { expect, test, type Page } from "@playwright/test";

/**
 * B1.7 sign-in in a real browser, against the mock API (MSW, mock mode).
 * Screenshots go to test-results/screenshots/{width}-0-sign-in*.png (1440px and 1024px).
 * The mock account and invite token are the ones in src/mocks/data.ts.
 */

const WIDTHS = [1440, 1024] as const;
const EMAIL = "alex@example.com";
const PASSWORD = "correct-horse-battery";
const INVITE_TOKEN = "mock-invite-7Kq2vX9pL4";

async function shot(page: Page, width: number, name: string) {
  await page.screenshot({ path: `test-results/screenshots/${String(width)}-0-sign-in${name}.png`, fullPage: true });
}

for (const width of WIDTHS) {
  test.describe(`at ${String(width)}px`, () => {
    test.use({ viewport: { width, height: 900 } });

    test("sign in, then onboarding opens; sign out from the user menu", async ({ page }) => {
      await page.goto("/onboarding/company?scenario=signed-out");
      await expect(page.getByRole("heading", { level: 1, name: "Sign in" })).toBeVisible();
      await expect(page).toHaveURL(/\/sign-in\?next=/);
      await shot(page, width, "");

      await page.getByLabel(/^Email/).fill(EMAIL);
      await page.getByLabel(/^Password/).fill("not-the-password");
      await page.getByRole("button", { name: "Sign in" }).click();
      await expect(page.getByRole("alert")).toHaveText("That email and password don't match.");
      await shot(page, width, "-error");

      await page.getByLabel(/^Password/).fill(PASSWORD);
      await page.getByRole("button", { name: "Sign in" }).click();
      await expect(page.getByRole("heading", { level: 1, name: "Set up your analytics" })).toBeVisible();
      await expect(page).toHaveURL(/\/onboarding\/company/);

      await page.getByRole("button", { name: /Account menu/ }).click();
      await expect(page.getByRole("menu")).toBeVisible();
      await page.getByRole("menuitem", { name: "Invite a colleague" }).focus();
      await shot(page, width, "-user-menu");

      await page.getByRole("menuitem", { name: "Sign out" }).click();
      await expect(page.getByRole("heading", { level: 1, name: "Sign in" })).toBeVisible();
      await expect(page).toHaveURL("/sign-in");
    });

    test("an invited colleague sets a password and starts onboarding", async ({ page }) => {
      await page.goto(`/invite/${INVITE_TOKEN}?scenario=signed-out`);
      await expect(page.getByRole("heading", { level: 1, name: "Set your password" })).toBeVisible();
      await expect(page).toHaveURL("/invite"); // the token has left the address bar
      await shot(page, width, "-invite");

      await page.getByLabel(/^New password/).fill("short");
      await page.getByLabel(/^Confirm password/).fill("short");
      await page.getByRole("button", { name: "Set password and continue" }).click();
      await expect(page.getByText("Use at least 10 characters.")).toBeVisible();
      await shot(page, width, "-invite-errors");

      await page.getByLabel(/^New password/).fill("a-long-enough-password");
      await page.getByLabel(/^Confirm password/).fill("a-long-enough-password");
      await page.getByRole("button", { name: "Set password and continue" }).click();
      await expect(page.getByRole("heading", { level: 1, name: "Set up your analytics" })).toBeVisible();
      await expect(page.getByRole("button", { name: /Account menu/ })).toContainText("sam@example.com");
    });

    test("a used invite link explains what to do", async ({ page }) => {
      await page.goto("/invite/not-a-real-invite");
      await page.getByLabel(/^New password/).fill("a-long-enough-password");
      await page.getByLabel(/^Confirm password/).fill("a-long-enough-password");
      await page.getByRole("button", { name: "Set password and continue" }).click();
      await expect(page.getByRole("alert")).toContainText("This invite link has expired or was already used.");
      await shot(page, width, "-invite-expired");
    });

    test("a viewer sees Screen 1 read-only", async ({ page }) => {
      await page.goto("/onboarding/company?role=viewer");
      await expect(page.getByLabel(/Company name/)).toBeDisabled();
      await expect(page.getByRole("button", { name: "Continue" })).toBeDisabled();
      await shot(page, width, "-role-viewer");
    });
  });
}
