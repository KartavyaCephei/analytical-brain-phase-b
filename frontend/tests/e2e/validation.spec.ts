import { expect, test, type Page } from "@playwright/test";

/**
 * B5.3 Screen 6 (Check the numbers) in a real browser, against the mock API (MSW, mock
 * mode): enter numbers, check them, read the reason, apply the fix and reach Publish.
 * Screenshots go to test-results/screenshots at 1440px and 1024px.
 */

const WIDTHS = [1440, 1024] as const;
const SCREEN = "/onboarding/check-numbers";

async function shot(page: Page, width: number, name: string) {
  await page.screenshot({ path: `test-results/screenshots/${String(width)}-6-${name}.png`, fullPage: true });
}

async function fillRow(page: Page, n: number, metric: string, value: string) {
  await page.getByLabel(`Metric ${String(n)}`).selectOption({ label: metric });
  await page.getByLabel(`Period ${String(n)}`).selectOption({ index: 1 });
  await page.getByLabel(`Your number ${String(n)}`).fill(value);
}

for (const width of WIDTHS) {
  test(`check the numbers, apply the fix and publish at ${String(width)}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    await page.goto("/?stage=validating");
    await expect(page).toHaveURL(SCREEN);
    await expect(page.getByRole("heading", { level: 1, name: "Check the numbers" })).toBeVisible();
    await expect(page.getByLabel("Metric 3")).toBeVisible();
    await shot(page, width, "empty");

    await fillRow(page, 1, "Primary Sales Value", "412300000");
    await fillRow(page, 2, "Tertiary Volume", "4080000");
    await fillRow(page, 3, "Active Retailers", "41230");
    await page.getByRole("button", { name: "Check numbers" }).click();

    await expect(page.getByText("3.2% higher").first()).toBeVisible();
    await expect(page.getByText("We found the likely reason:")).toBeVisible();
    await expect(page.getByRole("button", { name: "Publish" })).toBeDisabled();
    await shot(page, width, "results");

    await page.getByRole("button", { name: "Apply fix" }).click();
    await expect(page.getByRole("button", { name: "Apply fix" })).toHaveCount(0);
    await expect(page.getByRole("button", { name: "Publish" })).toBeEnabled();
    await shot(page, width, "fixed");
  });
}
