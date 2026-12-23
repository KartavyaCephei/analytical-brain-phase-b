import { expect, test, type Page } from "@playwright/test";

/**
 * B1.6 Screen 3 (Choose your data) in a real browser, against the mock API (MSW, mock
 * mode). Screenshots of every state go to test-results/screenshots at 1440px and 1024px.
 */

const WIDTHS = [1440, 1024] as const;

async function shot(page: Page, width: number, name: string, fullPage = true) {
  await page.screenshot({ path: `test-results/screenshots/${String(width)}-3-${name}.png`, fullPage });
}

/** Screens 1 and 2, so the mock onboarding reaches Review 1. */
async function reachChooseData(page: Page, query = "") {
  await page.goto(`/${query}`);
  await page.getByLabel(/Company name/).fill("Acme Cables");
  await page.getByLabel(/Company website/).fill("acme-cables.example");
  await page.getByRole("button", { name: "Continue" }).click();
  await page.getByLabel(/^Host/).fill("db.acme-cables.example");
  await page.getByLabel(/^Database(?! type)/).fill("analytics");
  await page.getByLabel(/^Username/).fill("readonly_user");
  await page.getByLabel(/^Password/).fill("not-a-real-password");
  await page.getByRole("button", { name: "Test and connect" }).click();
  await expect(page.getByRole("heading", { level: 1, name: "Choose your data" })).toBeVisible();
  await expect(page.getByRole("checkbox", { name: "Use pri_sales19" })).toBeVisible();
}

test("phone columns open separately and return focus to the table", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 850 });
  await page.goto("/onboarding/choose-data?stage=review_1");
  const trigger = page.getByRole("button", { name: "Show columns of gl_entries" });
  await trigger.click();
  await expect(page.getByRole("dialog", { name: "Columns" })).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(trigger).toBeFocused();
});

test("selection filters work without a category sidebar", async ({ page }) => {
  await page.goto("/onboarding/choose-data?stage=review_1");
  const ledger = page.getByRole("checkbox", { name: "Use gl_entries" });
  await expect(ledger).toBeVisible();
  await expect(page.getByText("Backups, test copies and empty tables are not selected.")).toHaveCount(0);
  await expect(page.getByLabel("Grouped by")).toHaveCount(0);
  await expect(page.locator('th[scope="colgroup"]')).toHaveCount(0);
  const title = await page.getByRole("heading", { level: 1 }).boundingBox();
  const search = await page.getByLabel("Search tables and columns").boundingBox();
  if (!title || !search) throw new Error("Missing heading or search");
  expect(search.y - title.y - title.height).toBeLessThan(85);
  await expect(page.getByRole("navigation", { name: "Table categories" })).toHaveCount(0);
  await expect(page.getByRole("checkbox", { name: "Use pri_sales19" })).toBeVisible();
  await ledger.uncheck();
  await page.getByRole("button", { name: "Selected", exact: true }).click();
  await expect(ledger).toHaveCount(0);
  await page.getByRole("button", { name: "Unselected", exact: true }).click();
  await expect(ledger).not.toBeChecked();
});

for (const width of WIDTHS) {
  test.describe(`at ${String(width)}px`, () => {
    test.use({ viewport: { width, height: 900 } });

    test("choose tables, look at columns, see the copy warning, then submit", async ({ page }) => {
      await reachChooseData(page);
      await expect(page.getByText("We found 146 tables. We've selected 74 that look useful.")).toBeVisible();
      await expect(page.getByText("74 of 146 selected")).toBeVisible();
      await expect(page.getByRole("button", { name: "Use these tables" })).toBeEnabled();
      await shot(page, width, "choose-data", false);
      await shot(page, width, "choose-data-full");

      await page.getByRole("button", { name: "Show columns of secondary_kd_data19" }).click();
      const panel = page.getByRole("region", { name: "Columns of secondary_kd_data19" });
      await expect(panel.getByRole("checkbox", { name: "Use column MobileNumber" })).not.toBeChecked();
      await panel.scrollIntoViewIfNeeded();
      const grid = await page.getByRole("table").boundingBox();
      const columns = await panel.boundingBox();
      if (!grid || !columns) throw new Error("Missing table or columns");
      expect(columns.x).toBeGreaterThanOrEqual(grid.x + grid.width - 1);
      await shot(page, width, "columns", false);

      const wide = "dealer_scheme_performance_monthly_snapshot_with_regional_breakdowns_fy2026";
      await page.getByRole("button", { name: `Show columns of ${wide}` }).click();
      const widePanel = page.getByRole("region", { name: `Columns of ${wide}` });
      await expect(widePanel.getByText("128 columns")).toBeVisible();
      await widePanel.scrollIntoViewIfNeeded();
      await shot(page, width, "wide-table-columns", false);

      await page.getByLabel("View", { exact: true }).selectOption({ label: "All" });
      await expect(page.getByRole("button", { name: /^Backups and test copies/ })).toHaveCount(0);
      await page.getByRole("checkbox", { name: "Use sales_orders_bkp" }).check();
      const warning = page.getByText("This looks like a copy of sales_orders. Using both can double count.");
      await expect(warning).toBeVisible();
      await expect(page.getByText("All changes saved")).toBeVisible();
      await warning.scrollIntoViewIfNeeded();
      await shot(page, width, "copy-warning", false);

      await page.getByLabel("Search tables and columns").fill("no_such_table_anywhere");
      await expect(page.getByText("No tables match “no_such_table_anywhere”.")).toBeVisible();
      await shot(page, width, "empty-search", false);
      await page.getByRole("button", { name: "Clear search" }).click();

      await page.getByRole("button", { name: /Use these tables/ }).click();
      await expect(page.getByRole("heading", { level: 1, name: "We're analysing your data" })).toBeVisible();
      await expect(page).toHaveURL("/onboarding/working");
      await shot(page, width, "working");
    });

    test("saving that keeps failing shows a banner with Retry", async ({ page }) => {
      await reachChooseData(page, "?scenario=save-fails");

      await page.getByRole("checkbox", { name: "Use pri_sales19" }).uncheck();

      const banner = page.getByRole("alert");
      await expect(banner).toContainText("We couldn't save your last changes.");
      await expect(page.getByText("Not saved", { exact: true })).toBeVisible();
      await expect(page.getByRole("button", { name: "Retry saving" })).toBeVisible();
      await shot(page, width, "save-failed-footer", false);
      await page.getByRole("heading", { level: 1, name: "Choose your data" }).scrollIntoViewIfNeeded();
      await shot(page, width, "save-failed", false);
    });

    test("nothing selected: the primary action is disabled and says why", async ({ page }) => {
      await reachChooseData(page);

      await page.getByRole("checkbox", { name: "Select all tables in this view" }).uncheck();

      await expect(page.getByText("0 of 146 selected")).toBeVisible();
      await expect(page.getByRole("button", { name: /Use these tables/ })).toBeDisabled();
      await expect(page.getByText("Select at least 1 table to continue.")).toBeVisible();
      await shot(page, width, "nothing-selected", false);
    });
  });
}
