import { expect, test, type Page } from "@playwright/test";

/**
 * Screen 5, Tab 6 (What drives your numbers, B4.5) in a real browser, against the mock API
 * (MSW, mock mode). Screenshots go to test-results/screenshots at 1440px and 1024px.
 */

const WIDTHS = [1440, 1024] as const;
const SCREEN = "/onboarding/confirm-logic";

async function shot(page: Page, width: number, name: string, fullPage = false) {
  await page.screenshot({ path: `test-results/screenshots/${String(width)}-5-drivers-${name}.png`, fullPage });
}

async function openDrivers(page: Page, query = "") {
  await page.goto(`/?stage=review_3${query}`);
  await expect(page.getByRole("heading", { level: 1, name: "Confirm your business logic" })).toBeVisible();
  await expect(page).toHaveURL(SCREEN);
  const tabs = page.getByRole("tablist", { name: "Business logic sections" });
  // The screen opens in the guided review; "Browse all" shows the tabs.
  await expect(tabs.or(page.getByRole("button", { name: "Browse all" }))).toBeVisible();
  if (!(await tabs.isVisible())) await page.getByRole("button", { name: "Browse all" }).click();
  await page
    .getByRole("tablist", { name: "Business logic sections" })
    .getByRole("tab", { name: /^What drives your numbers/ })
    .click();
  const panel = page.getByRole("tabpanel");
  await expect(panel).toBeVisible();
  return panel;
}

for (const width of WIDTHS) {
  test.describe(`at ${String(width)}px`, () => {
    test.use({ viewport: { width, height: 900 } });

    test("one card per metric, with the bar chart and its summary", async ({ page }) => {
      const panel = await openDrivers(page);
      const tertiary = panel.getByRole("article", { name: "Tertiary Volume" });
      await expect(tertiary.getByRole("group", { name: "Made up of:" })).toContainText("Active Retailers × Coils Scanned");
      await expect(tertiary.getByRole("group", { name: "Made up of:" })).toContainText("adds up");
      await expect(tertiary.getByRole("group", { name: "Usually explained by:" })).toContainText(
        "Zone · Product group · Area sales manager",
      );
      await expect(tertiary.getByRole("group", { name: "Compared with:" })).toContainText("Target · Same month last year");
      await expect(tertiary.getByRole("group", { name: "Outside factors we'll watch:" })).toContainText("Festival dates");
      await expect(tertiary.getByText(/^Zone explains 52% of the changes in Tertiary Volume/)).toBeVisible();
      // The chart is drawn (SVG) next to its text summary.
      await expect(tertiary.locator("svg").first()).toBeVisible();
      await expect(panel.getByRole("article")).toHaveCount(6);
      await expect(
        panel.getByRole("article", { name: "Primary Sales Value" }).getByText("Doesn't add up"),
      ).toBeVisible();
      await shot(page, width, "list");
      await shot(page, width, "list-full", true);

      await panel.getByRole("searchbox", { name: "Search metrics" }).fill("retail");
      await expect(panel.getByRole("article")).toHaveCount(1);
      await shot(page, width, "search");
    });

    test("technical words for the data team only; viewers get no buttons", async ({ page }) => {
      let panel = await openDrivers(page);
      await expect(panel.getByRole("article", { name: "Primary Sales Value" }).getByText("formula · dimension · external")).toBeVisible();

      panel = await openDrivers(page, "&role=business_reviewer");
      const sales = panel.getByRole("article", { name: "Primary Sales Value" });
      await expect(sales).toBeVisible();
      await expect(sales.getByText("formula · dimension · external")).toHaveCount(0);
      await shot(page, width, "business-reviewer");

      panel = await openDrivers(page, "&role=viewer");
      await expect(panel.getByRole("article", { name: "Primary Sales Value" })).toBeVisible();
      await expect(panel.getByRole("button", { name: /^Confirm what drives/ })).toHaveCount(0);
    });

    test("empty and error states", async ({ page }) => {
      let panel = await openDrivers(page, "&model=empty");
      await expect(panel.getByText("We haven't found what drives your numbers yet.")).toBeVisible();
      await shot(page, width, "empty");

      panel = await openDrivers(page, "&model=error");
      const alert = panel.getByRole("alert");
      await expect(alert).toContainText("We couldn't load what drives your numbers.");
      await expect(alert.getByRole("button", { name: "Retry" })).toBeVisible();
      await shot(page, width, "error");
    });
  });
}
