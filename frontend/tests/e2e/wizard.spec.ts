import { expect, test, type Page } from "@playwright/test";

/**
 * B6.4 The whole wizard as one journey in a real browser, against the mock API (MSW, mock
 * mode): company -> read-only connection -> choose tables -> Working -> Review 2 -> Working
 * -> Review 3 -> Screen 6 -> Screen 7.
 *
 * Mock limit: the mock API never moves the stage on its own while the Working screen is
 * open (no analysis or modelling simulation). Where the server would finish that work, the
 * test reloads with ?stage=<next review>, which restarts the in-memory mock; the cards for
 * the reviews come from ?cards=answered (the guided review already done by this user).
 */

const heading = (page: Page, name: string) => page.getByRole("heading", { level: 1, name });

test.use({ viewport: { width: 1440, height: 900 } });

test("a user walks the whole wizard from company to the last review", async ({ page }) => {
  // Screen 1: company.
  await page.goto("/");
  await expect(heading(page, "Set up your analytics")).toBeVisible();
  await page.getByLabel(/Company name/).fill("Acme Cables");
  await page.getByLabel(/Company website/).fill("acme-cables.example");
  await page.getByRole("button", { name: "Continue" }).click();

  // Screen 2: a read-only connection.
  await expect(heading(page, "Connect your database")).toBeVisible();
  await expect(page).toHaveURL("/onboarding/connect");
  await expect(page.getByText("Acme Cables", { exact: true })).toBeVisible();
  await page.getByLabel(/^Host/).fill("db.acme-cables.example");
  await page.getByLabel(/^Database(?! type)/).fill("analytics");
  await page.getByLabel(/^Username/).fill("readonly_user");
  await page.getByLabel(/^Password/).fill("not-a-real-password");
  await page.getByRole("button", { name: "Test and connect" }).click();
  await expect(page.getByText("Read-only access confirmed", { exact: true })).toBeVisible();
  await expect(page.getByText("Found 146 tables")).toBeVisible();

  // Screen 3: choose tables.
  await expect(heading(page, "Choose your data")).toBeVisible();
  await expect(page).toHaveURL("/onboarding/choose-data");
  await expect(page.getByText("74 of 146 selected")).toBeVisible();
  await page.getByRole("checkbox", { name: "Use pri_sales19" }).uncheck();
  await expect(page.getByText("73 of 146 selected")).toBeVisible();
  await expect(page.getByText("All changes saved")).toBeVisible();
  await page.getByRole("button", { name: /Use these tables/ }).click();

  // Working (analysing).
  await expect(heading(page, "We're analysing your data")).toBeVisible();
  await expect(page).toHaveURL("/onboarding/working");

  // The server finishes analysing: Review 2 opens.
  await page.goto("/?stage=review_2&cards=answered");
  await expect(heading(page, "Check our understanding")).toBeVisible();
  await expect(page).toHaveURL("/onboarding/check-understanding");
  const guided2 = page.getByRole("region", { name: "Guided review" });
  await expect(guided2.getByText("Item 1 of 1")).toBeVisible();
  await page.getByRole("button", { name: "Confirm and continue" }).click();
  const dialog2 = page.getByRole("dialog", { name: "Submit your review?" });
  await expect(dialog2).toContainText("You confirmed 9, changed 2, marked 1 not right. 214 were auto-approved.");
  await dialog2.getByRole("button", { name: "Submit" }).click();

  // Working (building the model).
  await expect(heading(page, "We're analysing your data")).toBeVisible();
  await expect(page).toHaveURL("/onboarding/working");

  // The server finishes modelling: Review 3 opens.
  await page.goto("/?stage=review_3&cards=answered");
  await expect(heading(page, "Confirm your business logic")).toBeVisible();
  await expect(page).toHaveURL("/onboarding/confirm-logic");
  const submit3 = page.getByRole("button", { name: "Confirm and check numbers" });
  await expect(submit3).toBeEnabled();
  await submit3.click();
  const dialog3 = page.getByRole("dialog", { name: "Submit your review?" });
  await expect(dialog3).toContainText(/You confirmed \d+, changed 1, marked 1 not right\. 4 were auto-approved\./);
  await dialog3.getByRole("button", { name: "Submit" }).click();
  // Review 3's submit moves the stage to "validating": Screen 6's route.
  await expect(page).toHaveURL("/onboarding/check-numbers");

  // Screen 6: enter numbers, check them, apply the suggested fix, publish.
  await expect(heading(page, "Check the numbers")).toBeVisible();
  const fillRow = async (n: number, metric: string, value: string) => {
    await page.getByLabel(`Metric ${String(n)}`).selectOption({ label: metric });
    await page.getByLabel(`Period ${String(n)}`).selectOption({ index: 1 });
    await page.getByLabel(`Your number ${String(n)}`).fill(value);
  };
  await fillRow(1, "Primary Sales Value", "412300000");
  await fillRow(2, "Tertiary Volume", "4080000");
  await fillRow(3, "Active Retailers", "41230");
  await page.getByRole("button", { name: "Check numbers" }).click();
  await expect(page.getByText("3.2% higher").first()).toBeVisible();
  await expect(page.getByRole("button", { name: "Publish" })).toBeDisabled();
  await page.getByRole("button", { name: "Apply fix" }).click();
  await expect(page.getByRole("button", { name: "Publish" })).toBeEnabled();
  await page.getByRole("button", { name: "Publish" }).click();

  // Screen 7: publishing moves the stage to "published" and opens the ready screen.
  await expect(page).toHaveURL("/onboarding/ready");
  await expect(page.getByRole("heading", { level: 1, name: /You're ready/ })).toBeVisible();
  await expect(page.getByRole("article")).toHaveCount(3);
});
