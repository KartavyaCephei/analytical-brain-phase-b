import { expect, test, type Page } from "@playwright/test";

/**
 * The rule builder (B3.5) and metric builder (B3.6), opened from Screen 5 in a real browser
 * against the mock API (MSW, mock mode). Screenshots go to test-results/screenshots at
 * 1440px and 1024px.
 */

const WIDTHS = [1440, 1024] as const;
const SCREEN = "/onboarding/confirm-logic";

async function shot(page: Page, width: number, name: string) {
  await page.screenshot({ path: `test-results/screenshots/${String(width)}-5-${name}.png` });
}

async function openTab(page: Page, name: RegExp) {
  await page.goto("/?stage=review_3");
  await expect(page.getByRole("heading", { level: 1, name: "Confirm your business logic" })).toBeVisible();
  await expect(page).toHaveURL(SCREEN);
  const tabs = page.getByRole("tablist", { name: "Business logic sections" });
  // The screen opens in the guided review; "Browse all" shows the tabs.
  await expect(tabs.or(page.getByRole("button", { name: "Browse all" }))).toBeVisible();
  if (!(await tabs.isVisible())) await page.getByRole("button", { name: "Browse all" }).click();
  await page.getByRole("tablist", { name: "Business logic sections" }).getByRole("tab", { name }).click();
  await expect(page.getByRole("tabpanel")).toBeVisible();
}

for (const width of WIDTHS) {
  test.describe(`at ${String(width)}px`, () => {
    test.use({ viewport: { width, height: 900 } });

    test("rule builder: conditions from real values, live preview, discard and save", async ({ page }) => {
      await openTab(page, /^Business rules/);
      await page.getByRole("button", { name: "Create a rule" }).click();
      const panel = page.getByRole("dialog", { name: "Create a business rule" });
      await expect(panel.getByRole("group", { name: "Condition 1" })).toBeVisible();
      await shot(page, width, "rule-builder-empty");

      await panel.getByRole("textbox", { name: /Rule name/ }).fill("Ignore junk scans");
      const row = panel.getByRole("group", { name: "Condition 1" });
      await row.getByRole("combobox", { name: "Column" }).selectOption({ label: "Garbage Flag" });
      await row.getByRole("combobox", { name: "Comparison" }).selectOption({ label: "is" });
      const value = row.getByRole("combobox", { name: "Value" });
      await value.click();
      await expect(row.getByRole("listbox", { name: "Value" }).getByRole("option", { name: /^Y/ })).toBeVisible();
      await shot(page, width, "rule-builder-values");
      await row.getByRole("listbox", { name: "Value" }).getByRole("option", { name: /^Y/ }).click();
      await expect(value).toHaveValue("Y");

      const preview = panel.getByRole("region", { name: "Preview" });
      await expect(preview.getByText(/^Excludes [\d,]+ of [\d,]+ rows in Tertiary Scans/)).toBeVisible();
      await expect(panel).not.toContainText(/\bSQL\b|SELECT|WHERE/);
      await shot(page, width, "rule-builder-preview");

      // Groups, per-month calculations and result labels.
      await panel.getByRole("radio", { name: /Put records into groups/ }).check();
      await panel.getByRole("combobox", { name: "For each" }).selectOption({ label: "Retailer" });
      await panel.getByRole("combobox", { name: "Per" }).selectOption({ label: "Month" });
      await panel.getByRole("button", { name: /^Add condition$/ }).click();
      const second = panel.getByRole("group", { name: "Condition 2" });
      await second.getByRole("combobox", { name: "Calculation" }).selectOption({ label: "Number of" });
      await second.getByRole("combobox", { name: "Column" }).selectOption({ label: "Scan Code" });
      await second.getByRole("combobox", { name: "Comparison" }).selectOption({ label: "is at least (≥)" });
      await second.getByRole("textbox", { name: "Value" }).fill("20");
      await panel.getByRole("textbox", { name: /^Matching records are/ }).fill("Active");
      await panel.getByRole("textbox", { name: "Others are" }).fill("Inactive");
      await expect(preview.getByText(/retailers are Active/)).toBeVisible();
      await panel.getByRole("button", { name: /^Add group/ }).click();
      await shot(page, width, "rule-builder-groups");

      // Validation highlights the unfinished row in the new group.
      await panel.getByRole("button", { name: "Save rule" }).click();
      await expect(panel.getByRole("group", { name: "Condition 1 in group 1" })).toHaveAttribute("data-invalid", "true");
      await shot(page, width, "rule-builder-invalid");

      await page.keyboard.press("Escape");
      const ask = page.getByRole("alertdialog", { name: "Discard changes?" });
      await expect(ask).toBeVisible();
      await shot(page, width, "rule-builder-discard");
      await ask.getByRole("button", { name: "Keep editing" }).click();

      await panel.getByRole("button", { name: "Remove group 1" }).click();
      await panel.getByRole("button", { name: "Save rule" }).click();
      await expect(panel).toBeHidden();
      await expect(page.getByRole("status").filter({ hasText: "Rule saved" })).toBeVisible();
    });

    test("rule builder: a taken name is explained next to the name", async ({ page }) => {
      await openTab(page, /^Business rules/);
      await page.getByRole("button", { name: "Edit Active retailer" }).click();
      const panel = page.getByRole("dialog", { name: "Edit business rule" });
      await expect(panel.getByRole("textbox", { name: /Rule name/ })).toHaveValue("Active retailer");
      await panel.getByRole("textbox", { name: /Rule name/ }).fill("Exclude junk scans");
      await panel.getByRole("button", { name: "Save rule" }).click();
      await expect(panel.getByText("A rule with this name already exists. Choose another name.")).toBeVisible();
      await shot(page, width, "rule-builder-edit-409");
    });

    test("metric builder: disabled Total with its reason, preview with trend, ratio and save", async ({ page }) => {
      await openTab(page, /^Metrics/);
      await page.getByRole("button", { name: "Create a metric" }).click();
      const panel = page.getByRole("dialog", { name: "Create a metric" });
      await expect(panel.getByRole("combobox", { name: "Table" })).toBeVisible();
      await shot(page, width, "metric-builder-empty");

      await panel.getByRole("textbox", { name: /Metric name/ }).fill("Net sales");
      await panel.getByRole("combobox", { name: "Table" }).selectOption({ label: "Sales Orders" });
      await panel.getByRole("combobox", { name: "Column" }).selectOption({ label: "Discount %" });
      const how = panel.getByRole("group", { name: "How" });
      const total = how.getByRole("button", { name: "Total", exact: true });
      await expect(total).toHaveAttribute("aria-disabled", "true");
      await total.hover();
      await expect(page.getByRole("tooltip").filter({ hasText: "This column is already a percentage" })).toBeVisible();
      await shot(page, width, "metric-builder-not-additive");

      await panel.getByRole("combobox", { name: "Column" }).selectOption({ label: "Net Amount" });
      await how.getByRole("button", { name: "Total", exact: true }).click();
      await panel.getByRole("combobox", { name: "Which records?" }).click();
      await page.getByRole("option", { name: /Exclude cancelled orders/ }).click();
      await panel.getByRole("combobox", { name: "Unit" }).fill("₹");
      const preview = panel.getByRole("region", { name: "Preview" });
      await expect(preview.getByText("Nov 2026", { exact: true })).toBeVisible();
      await expect(preview.getByText(/in Jun 2026, .* in Nov 2026\./)).toBeVisible();
      await shot(page, width, "metric-builder-preview");

      await panel.getByRole("radio", { name: "Divide one metric by another" }).check();
      await panel.getByRole("combobox", { name: "Metric to divide" }).selectOption({ label: "Primary Sales Value" });
      await panel.getByRole("combobox", { name: "Divide by" }).selectOption({ label: "Confirmed Orders" });
      await expect(preview.getByText("Nov 2026", { exact: true })).toBeVisible();
      await shot(page, width, "metric-builder-ratio");

      await panel.getByRole("textbox", { name: /Metric name/ }).fill("Average order value");
      await panel.getByRole("button", { name: "Save metric" }).click();
      await expect(panel).toBeHidden();
      await expect(page.getByRole("status").filter({ hasText: "Metric saved" })).toBeVisible();
    });
  });
}
