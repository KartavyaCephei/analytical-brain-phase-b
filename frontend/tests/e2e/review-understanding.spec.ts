import { expect, test, type Page } from "@playwright/test";

/**
 * B2.5 Screen 4 (Check our understanding, Review 2) in a real browser, against the mock
 * API (MSW, mock mode). Screenshots of every state go to test-results/screenshots at
 * 1440px and 1024px.
 */

const WIDTHS = [1440, 1024] as const;
const SCREEN = "/onboarding/check-understanding";

async function shot(page: Page, width: number, name: string, fullPage = false) {
  await page.screenshot({ path: `test-results/screenshots/${String(width)}-4-${name}.png`, fullPage });
}

async function openReview(page: Page, query = "?scenario=review-2") {
  await page.goto(`/${query}`);
  await expect(page.getByRole("heading", { level: 1, name: "Check our understanding" })).toBeVisible();
  await expect(page).toHaveURL(SCREEN);
}

async function openTab(page: Page, name: RegExp) {
  await page.getByRole("tab", { name }).click();
  await expect(page.getByRole("tabpanel")).toBeVisible();
}

for (const width of WIDTHS) {
  test.describe(`at ${String(width)}px`, () => {
    test.use({ viewport: { width, height: 900 } });

    test("guided review, then browse every tab", async ({ page }) => {
      await openReview(page);
      const guided = page.getByRole("region", { name: "Guided review" });
      await expect(page.getByText("11 need you · 214 auto-approved")).toBeVisible();
      await expect(guided.getByText("Item 1 of 11")).toBeVisible();
      await expect(guided.getByRole("heading", { level: 2, name: "Tertiary Scans" })).toBeVisible();
      await expect(guided.getByText("Coil scans rose 6% in November.")).toBeVisible();
      const overview = page.getByRole("complementary", { name: "Review overview" });
      await expect(overview).toContainText("Active Electricians");
      const tabs = page.getByRole("tablist", { name: "Review sections" });
      await expect(tabs.getByRole("tab")).toHaveCount(7);
      await expect(page.getByRole("button", { name: "Browse all" })).toHaveCount(0);
      const globe = await overview.locator('[data-motion="observatory"]').boundingBox();
      const article = await guided.getByRole("article").boundingBox();
      const heading = await page.getByRole("heading", { level: 1 }).boundingBox();
      if (!globe || !article || !heading) throw new Error("Missing review layout");
      expect(globe.width).toBeGreaterThanOrEqual(370);
      expect(heading.y + heading.height).toBeLessThan(globe.y);
      expect((await tabs.boundingBox())?.x).toBeGreaterThanOrEqual(globe.x + globe.width);
      expect(article.x).toBeGreaterThan(globe.x + globe.width);
      expect(article.width).toBeGreaterThan(width * 0.57);
      await shot(page, width, "guided");
      await shot(page, width, "guided-full", true);

      await page.getByRole("button", { name: "Keyboard shortcuts" }).click();
      await shot(page, width, "shortcuts");
      await page.getByRole("button", { name: "Keyboard shortcuts" }).click();

      await page.keyboard.press("c");
      await expect(guided.getByText("Item 2 of 11")).toBeVisible();
      await page.getByRole("button", { name: "Not right" }).click();
      await expect(page.getByRole("group", { name: "Why is this not right?" })).toBeVisible();
      await shot(page, width, "not-right");
      await page.getByRole("button", { name: "Wrong name" }).click();
      await expect(page.getByRole("textbox", { name: "Business name" })).toBeVisible();
      await shot(page, width, "edit");
      await page.getByRole("button", { name: "Cancel" }).click();
      await expect(page.getByText("All changes saved")).toBeVisible();

      await openTab(page, /Your business/);
      await expect(overview.locator('[data-motion="observatory"]')).toBeVisible();
      await tabs.getByRole("tab", { name: /Guided review/ }).click();
      await expect(guided.getByText("Item 2 of 11")).toBeVisible();
      await expect(page.getByRole("tablist", { name: "Review sections" })).toBeVisible();
      await openTab(page, /Your business/);
      await shot(page, width, "tab-business");

      await openTab(page, /Tables & columns/);
      // Misnamed tables first (already confirmed above, so collapsed to one line).
      await expect(page.getByRole("tabpanel").getByRole("article").first()).toHaveAttribute("aria-label", "Tertiary Scans");
      await page.getByRole("article", { name: "Dealer Scheme Payouts" }).getByRole("button", { name: /Columns/ }).click();
      await shot(page, width, "tab-tables");
      await page.getByRole("checkbox", { name: "Select Dealer Scheme Payouts" }).check();
      await expect(page.getByRole("region", { name: "Bulk actions" })).toContainText("1 selected");
      await shot(page, width, "bulk-bar");
      await page.getByRole("region", { name: "Bulk actions" }).getByRole("button", { name: "Confirm all" }).click();
      await expect(page.getByText("Confirmed 1 item")).toBeVisible();
      await shot(page, width, "bulk-undo-toast");

      await openTab(page, /Personal data/);
      await expect(page.getByRole("button", { name: /Hide all personal data/ })).toHaveAttribute("aria-pressed", "true");
      await shot(page, width, "tab-personal-data");
      await page.getByRole("combobox", { name: "What we'll do with Mobile Number (3 tables)" }).selectOption({ label: "Show" });
      await expect(page.getByRole("alertdialog")).toContainText("Anyone with access will see this data. Are you sure?");
      await shot(page, width, "show-confirmation");
      await page.getByRole("alertdialog").getByRole("button", { name: "Cancel" }).click();

      await openTab(page, /Data problems/);
      await expect(page.getByText("We fix this in our model. Your database is never changed.")).toBeVisible();
      await shot(page, width, "tab-data-problems");
      await page.getByRole("article", { name: "Retailer type is written in different ways" }).getByRole("button", { name: /Why we think this/ }).click();
      const drawer = page.getByRole("dialog", { name: "Why we think this" });
      await expect(drawer.getByText("Most rows use “Retailer”; 4% use another spelling.")).toBeVisible();
      await shot(page, width, "evidence-drawer");
      await page.keyboard.press("Escape");
      await expect(drawer).toBeHidden();

      await openTab(page, /Terms/);
      await expect(page.getByText("We weren't sure — please check")).toBeVisible();
      await shot(page, width, "tab-terms");

      await openTab(page, /Auto-approved/);
      await expect(page.getByText("214 items")).toBeVisible();
      await shot(page, width, "tab-auto-approved");

      await expect(page.getByRole("button", { name: "Confirm and continue" })).toBeDisabled();
      await page.getByRole("button", { name: "Confirm and continue" }).scrollIntoViewIfNeeded();
      await shot(page, width, "submit-blocked");
    });

    test("submit summary, then the Working screen", async ({ page }) => {
      await openReview(page, "?scenario=review-2&cards=answered");
      // The item skipped earlier comes back last; it doesn't block submitting.
      await expect(page.getByRole("region", { name: "Guided review" }).getByText("Item 1 of 1")).toBeVisible();
      await expect(page.getByText(/^Nothing needs you/)).toBeVisible();
      await shot(page, width, "skipped-left");

      await page.getByRole("button", { name: "Confirm and continue" }).click();
      const dialog = page.getByRole("dialog", { name: "Submit your review?" });
      await expect(dialog).toContainText("You confirmed 9, changed 2, marked 1 not right. 214 were auto-approved.");
      await shot(page, width, "submit-summary");
      await dialog.getByRole("button", { name: "Submit" }).click();
      await expect(page.getByRole("heading", { level: 1, name: "We're analysing your data" })).toBeVisible();
    });

    test("business reviewers see no technical names", async ({ page }) => {
      await openReview(page, "?scenario=review-2&role=business_reviewer");
      await expect(page.getByRole("region", { name: "Guided review" }).getByText("Item 1 of 7")).toBeVisible();
      await expect(page.getByText("dbo.sec_kd_scan_tbl")).toHaveCount(0);
      await shot(page, width, "business-reviewer");
    });

    test("data owners review personal data", async ({ page }) => {
      await openReview(page, "?scenario=review-2&role=data_owner");
      await expect(page.getByRole("region", { name: "Guided review" }).getByText("Item 1 of 4")).toBeVisible();
      await shot(page, width, "data-owner");
    });

    test("empty states", async ({ page }) => {
      await openReview(page, "?scenario=review-2&cards=empty");
      await expect(page.getByText("That's everything that needed you.")).toBeVisible();
      await shot(page, width, "finished");
      await page.getByRole("button", { name: "Review the rest" }).click();
      await openTab(page, /Data problems/);
      await expect(page.getByText("No data problems found.")).toBeVisible();
      await shot(page, width, "empty-data-problems");
      await openTab(page, /Personal data/);
      await expect(page.getByText("No personal data found.")).toBeVisible();
      await shot(page, width, "empty-personal-data");
    });

    test("saving that keeps failing shows a banner with Retry", async ({ page }) => {
      await openReview(page, "?stage=review_2&scenario=save-fails");
      await page.getByRole("button", { name: "Confirm and next" }).click();
      await expect(page.getByRole("alert")).toContainText("We couldn't save your last changes.");
      await expect(page.getByText("Not saved", { exact: true })).toBeVisible();
      await shot(page, width, "save-failed");
    });

    test("read-only after submitting", async ({ page }) => {
      await page.goto(`${SCREEN}?stage=modeling&cards=answered`);
      await expect(page.getByRole("button", { name: "Continue" })).toBeVisible();
      await expect(page.getByText("You've already checked our understanding.")).toHaveCount(0);
      await expect(page.getByRole("button", { name: "Continue" })).toBeEnabled();
      await shot(page, width, "read-only");
    });
  });
}
