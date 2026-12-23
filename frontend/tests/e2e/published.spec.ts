import { expect, test, type Page } from "@playwright/test";

/** Screen 7 (You're ready) in a real browser, against the mock API. Screenshots at 1440px and 1024px. */

const WIDTHS = [1440, 1024] as const;

async function shot(page: Page, width: number, name: string) {
  await page.screenshot({ path: `test-results/screenshots/${String(width)}-7-${name}.png`, fullPage: true });
}

for (const width of WIDTHS) {
  test.describe(`at ${String(width)}px`, () => {
    test.use({ viewport: { width, height: 900 } });

    test("three insight cards, three questions, the model summary", async ({ page }) => {
      await page.goto("/?stage=published");
      await expect(page).toHaveURL("/onboarding/ready");
      await expect(page.getByRole("heading", { level: 1, name: /You're ready/ })).toBeVisible();
      await expect(page.getByText(/Your data model is live: \d+ tables/)).toBeVisible();
      await expect(page.getByRole("article")).toHaveCount(3);
      await expect(page.getByRole("group", { name: "Try asking" }).getByRole("button")).toHaveCount(3);
      await expect(page.getByRole("button", { name: /Start asking questions/ })).toBeDisabled();
      await shot(page, width, "ready");
    });

    test("insights still being prepared", async ({ page }) => {
      await page.goto("/?stage=published&insights=preparing");
      await expect(page.getByText(/still preparing your first insights/)).toBeVisible();
      await shot(page, width, "preparing");
    });

    test("insights could not load", async ({ page }) => {
      await page.goto("/?stage=published&insights=error");
      // The app retries a failed request twice (about 3 s) before showing the error.
      await expect(page.getByText(/We couldn't load your insights/)).toBeVisible({ timeout: 15_000 });
      await shot(page, width, "error");
    });
  });
}
