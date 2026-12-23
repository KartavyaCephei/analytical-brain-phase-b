import { expect, test, type Page } from "@playwright/test";

/**
 * B4.4 Screen 5 as Review 3 (Confirm your business logic) in a real browser, against the
 * mock API (MSW, mock mode): questions in the guided review, the Questions tab, card
 * actions on the model tabs and submitting. Screenshots go to test-results/screenshots at
 * 1440px and 1024px.
 */

const WIDTHS = [1440, 1024] as const;
const SCREEN = "/onboarding/confirm-logic";

async function shot(page: Page, width: number, name: string, fullPage = false) {
  await page.screenshot({ path: `test-results/screenshots/${String(width)}-5r3-${name}.png`, fullPage });
}

async function openScreen(page: Page, query = "") {
  await page.goto(`/?stage=review_3${query}`);
  await expect(page.getByRole("heading", { level: 1, name: "Confirm your business logic" })).toBeVisible();
  await expect(page).toHaveURL(SCREEN);
}

async function openTab(page: Page, name: RegExp) {
  const tabs = page.getByRole("tablist", { name: "Business logic sections" });
  await expect(tabs).toBeVisible();
  await tabs.getByRole("tab", { name }).click();
  await expect(page.getByRole("tabpanel")).toBeVisible();
}

test("Levels actions stay on screen on phones", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 850 });
  await openScreen(page);
  await openTab(page, /^Levels/);
  await expect(page.getByRole("button", { name: "Edit Sales team" })).toBeVisible();
  const edit = await page.getByRole("button", { name: "Edit Sales team" }).boundingBox();
  if (!edit) throw new Error("Missing Levels edit action");
  expect(edit.x + edit.width).toBeLessThanOrEqual(390);
  expect(await page.locator("body").evaluate((body: { scrollWidth: number }) => body.scrollWidth)).toBeLessThanOrEqual(390);
});

for (const width of WIDTHS) {
  test.describe(`at ${String(width)}px`, () => {
    test.use({ viewport: { width, height: 900 } });

    test("keeps the rotating overview left of the tabs and remembers the guided item", async ({ page }) => {
      await openScreen(page);
      const tabs = page.getByRole("tablist", { name: "Business logic sections" });
      await expect(tabs.getByRole("tab")).toHaveCount(7);
      await expect(page.getByRole("button", { name: "Browse all" })).toHaveCount(0);
      const globe = page.locator('[data-motion="observatory"][data-scene="confirm-logic"]');
      const dial = await globe.boundingBox();
      const bar = await tabs.boundingBox();
      if (!dial || !bar) throw new Error("Missing review layout");
      expect(dial.width).toBeGreaterThanOrEqual(370);
      expect(bar.x).toBeGreaterThanOrEqual(dial.x + dial.width);
      const loop = globe.locator("[data-loop]").first();
      await expect(loop).toHaveCSS("animation-play-state", "running");
      await page.keyboard.press("ArrowDown");
      await expect(globe).toContainText("2 / 11");
      await openTab(page, /^Metrics/);
      await expect(globe).toBeVisible();
      const calculation = await page.getByRole("columnheader", { name: "How it's calculated" }).boundingBox();
      expect(calculation?.width).toBeGreaterThan(110);
      await tabs.getByRole("tab", { name: /^Guided review/ }).click();
      await expect(page.getByText("Item 2 of 11")).toBeVisible();
    });

    test("guided review: answer questions, a live Other count, then a metric", async ({ page }) => {
      await openScreen(page);
      const guided = page.getByRole("region", { name: "Guided review" });
      await expect(page.getByText("9 questions · 6 metrics ready to check")).toBeVisible();
      await expect(guided.getByText("Item 1 of 11")).toBeVisible();
      const question = guided.getByRole("article", { name: "When is a retailer “active”?" });
      await expect(question.getByText("Affects 4 metrics")).toBeVisible();
      await expect(question.getByRole("radio", { name: /20 or more scans/ })).toBeChecked();
      await expect(question.getByRole("radio", { name: /1 or more scans/ })).not.toBeChecked();
      await shot(page, width, "guided-question");
      await shot(page, width, "guided-question-full", true);

      await question.getByRole("textbox", { name: "Other value" }).fill("15");
      await expect(question.getByText(/50,000 active retailers/)).toBeVisible({ timeout: 1000 });
      await shot(page, width, "guided-other");
      await page.getByRole("button", { name: "Save answer and next" }).click();
      await expect(guided.getByText("Item 2 of 11")).toBeVisible();

      // Keyboard: C saves the shown question's answer (the suggested one) and moves on.
      await guided.getByRole("heading", { level: 2, name: "Which orders count as a sale?" }).click();
      await page.keyboard.press("c");
      await expect(guided.getByText("Item 3 of 11")).toBeVisible();
      await expect(page.getByText("7 questions · 6 metrics ready to check")).toBeVisible();

      for (let i = 0; i < 7; i += 1) await page.getByRole("button", { name: "Skip for now" }).click();
      await expect(guided.getByRole("heading", { level: 2, name: "Primary Sales Value" })).toBeVisible();
      await shot(page, width, "guided-metric");
    });

    test("questions tab: save, change and undo an answer", async ({ page }) => {
      await openScreen(page);
      await openTab(page, /^Questions/);
      const panel = page.getByRole("tabpanel");
      await shot(page, width, "questions");
      await shot(page, width, "questions-full", true);

      const junk = panel.getByRole("article", { name: "Which scans are junk?" });
      await junk.getByRole("button", { name: "Why we're asking" }).click();
      await expect(junk.getByText(/repeat a code that was already scanned/)).toBeVisible();
      await shot(page, width, "question-why");
      await junk.getByRole("button", { name: "Save answer" }).click();
      const saved = panel.getByRole("article", { name: "Which scans are junk?" });
      await expect(saved).toContainText("Junk scan = Garbage flag = Y");
      await shot(page, width, "question-saved");
      await saved.getByRole("button", { name: "Undo" }).click();
      await expect(panel.getByRole("article", { name: "Which scans are junk?" }).getByRole("button", { name: "Save answer" })).toBeVisible();

      const electrician = panel.getByRole("article", { name: "When is an electrician “active”?" });
      await electrician.getByRole("button", { name: "Save answer" }).click();
      await expect(electrician.getByRole("alert")).toHaveText("Choose an answer first.");
    });

    test("card actions on the model tabs, with bulk confirm and Undo", async ({ page }) => {
      await openScreen(page);
      await openTab(page, /^How tables connect/);
      const panel = page.getByRole("tabpanel");
      const risk = panel.getByRole("article", { name: "Sales Orders → Region Targets" });
      await risk.getByRole("button", { name: "Change" }).click();
      const dialog = page.getByRole("dialog", { name: "What should change?" });
      await expect(dialog).toBeVisible();
      await shot(page, width, "join-change");
      await dialog.getByRole("button", { name: "Wrong table" }).click();
      await expect(risk.getByText("Not right")).toBeVisible();

      await panel.getByRole("radio", { name: "List" }).click();
      await panel.getByRole("button", { name: "Confirm all high-confidence" }).click();
      await expect(page.getByText("Confirmed 2 high-confidence items")).toBeVisible();
      await shot(page, width, "joins-bulk");

      await openTab(page, /^Metrics/);
      await shot(page, width, "metrics-actions");
      await panel.getByRole("button", { name: "Primary Sales Value", exact: true }).click();
      const details = page.getByRole("dialog", { name: "Primary Sales Value" });
      await details.getByRole("button", { name: "Confirm" }).click();
      await expect(details.getByText("Confirmed")).toBeVisible();
      await shot(page, width, "metric-confirmed");
      await page.keyboard.press("Escape");

      await openTab(page, /^Business rules/);
      await shot(page, width, "rules-actions");
      await openTab(page, /^Levels/);
      await panel.getByRole("button", { name: "Confirm Sales team" }).click();
      await expect(panel.getByRole("article", { name: "Sales team" }).getByText("Confirmed")).toBeVisible();
    });

    test("submit: summary, then the next stage; read-only after", async ({ page }) => {
      await openScreen(page, "&cards=answered");
      const submit = page.getByRole("button", { name: "Confirm and check numbers" });
      await expect(submit).toBeEnabled();
      await shot(page, width, "answered");
      await submit.click();
      const dialog = page.getByRole("dialog", { name: "Submit your review?" });
      await expect(dialog).toContainText(/You confirmed \d+, changed 1, marked 1 not right\. 4 were auto-approved\./);
      await shot(page, width, "submit-summary");
      await dialog.getByRole("button", { name: "Submit" }).click();
      await expect(page).toHaveURL("/onboarding/check-numbers");
    });

    test("submit is blocked while items need you and points to the first one", async ({ page }) => {
      await openScreen(page);
      await expect(page.getByText("21 items still need you")).toBeVisible();
      await expect(page.getByRole("button", { name: "Confirm and check numbers" })).toBeDisabled();
      await page.getByRole("button", { name: "Go to the first one" }).click();
      await expect(page.getByRole("region", { name: "Guided review" }).getByText("Item 1 of 11")).toBeVisible();
    });

    test("read-only after submit and for a viewer", async ({ page }) => {
      await page.goto(`${SCREEN}?stage=validating&cards=answered`);
      await expect(page.getByRole("button", { name: "Continue" })).toBeVisible();
      await expect(page.getByText("You've already confirmed your business logic.")).toHaveCount(0);
      await openTab(page, /^Questions/);
      await expect(page.getByRole("tabpanel").getByText("Active retailer = 20 or more scans per month")).toBeVisible();
      await shot(page, width, "submitted");

      await openScreen(page, "&role=viewer");
      await openTab(page, /^Questions/);
      await expect(page.getByRole("tabpanel").getByRole("radio", { name: /20 or more scans/ }).first()).toBeDisabled();
      await shot(page, width, "viewer");
    });
  });
}
