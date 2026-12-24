import { expect, test, type Page } from "@playwright/test";

const cases = [
  "question-back", "cannot-answer", "no-data", "partial", "error", "no-access", "several-answers", "text-left-out", "notes", "old-data", "feedback",
  "blocks", "no-number", "data-problem", "target", "no-target", "rules", "masked", "small-groups", "level-down", "notice",
];
const pages = ["progress", "evidence", "history", "home", "dashboards", "dashboard", "charts"];
const sizes = { phone: { width: 375, height: 812 }, desktop: { width: 1440, height: 900 } };

async function check(page: Page, name: string) {
  const wide = await page.evaluate(() => {
    const el = document.documentElement;
    return [...document.querySelectorAll("body *")]
      .filter((x) => el.scrollWidth > el.clientWidth && x.getBoundingClientRect().right > el.clientWidth + 1)
      .slice(0, 5)
      .map((x) => x.tagName + "." + (x.getAttribute("class") ?? "").slice(0, 80));
  });
  expect(wide, "nothing is wider than the page").toEqual([]);
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBe(0);
  await page.screenshot({ path: `test-results/shots/${name}.png`, fullPage: true });
}

for (const [size, viewport] of Object.entries(sizes))
  for (const style of ["light", "dark"]) {
    test.describe(`${size} ${style}`, () => {
      test.use({ viewport, contextOptions: { reducedMotion: "reduce" } });
      const failures: string[] = [];
      test.beforeEach(async ({ page }) => {
        failures.length = 0;
        page.on("pageerror", (e) => failures.push(e.message));
        page.on("console", (m) => { if (m.type() === "error") failures.push(m.text()); });
        await page.goto("/#ask");
        await page.getByRole("button", { name: style === "dark" ? "Dark" : "Light", exact: true }).click();
        await expect(page.locator("html")).toHaveAttribute("data-theme", style);
      });
      test.afterEach(() => { expect(failures).toEqual([]); });

      test("Ask page and an answer", async ({ page }) => {
        await expect(page.getByRole("heading", { name: "What would you like to know?" })).toBeVisible();
        // The reset must not win over the design (order of the CSS layers).
        const example = page.getByRole("button", { name: "Net sales by region", exact: true });
        await expect(example).toHaveCSS("border-top-width", "1px");
        await expect(example).not.toHaveCSS("padding-left", "0px");
        await check(page, `${size}-${style}-ask`);
        await page.getByLabel("Your question").fill("How were net sales in November?");
        await page.keyboard.press("Enter");
        await expect(page.getByText("Reading your question")).toBeVisible();
        await page.getByRole("button", { name: "Show answer" }).click();
        await expect(page.getByText("Writing the text")).toBeVisible();
        await expect(page.getByRole("heading", { level: 1, name: /Net sales fell/ })).toBeVisible();
        await expect(page.locator("svg text").first()).toBeVisible();
        await check(page, `${size}-${style}-answer`);
      });
      test("old chat, conversations and evidence", async ({ page }) => {
        await page.goto("/#chat/c-1");
        await expect(page.getByRole("heading", { name: "Answer 25: €25,000" })).toBeInViewport();
        // CNV-6: older turns come above, and what the user reads stays in its place.
        const read = page.getByText("Question 16", { exact: true });
        for (const [first, next] of [["Question 16", "Question 6"], ["Question 6", "Question 1"]] as const) {
          const mark = page.getByText(first, { exact: true });
          await mark.evaluate((el) => { window.scrollTo(0, el.getBoundingClientRect().top + window.scrollY - 400); });
          const before = await mark.evaluate((el) => el.getBoundingClientRect().top);
          await expect(page.getByText(next, { exact: true })).toBeAttached();
          const after = await mark.evaluate((el) => el.getBoundingClientRect().top);
          expect(Math.abs(after - before), first + " stays in its place").toBeLessThan(3);
        }
        await expect(page.getByRole("button", { name: "Show older questions" })).toHaveCount(0);
        await expect(read).toHaveCount(1);
        await page.goto("/#chat/c-2");
        await expect(page.getByText("You no longer have access to this answer.")).toBeVisible();
        await check(page, `${size}-${style}-old-chat`);
        await page.getByRole("button", { name: "Evidence" }).click();
        await page.getByLabel("Choose the answer").selectOption({ index: 0 });
        await page.getByText("Calculate the result").click();
        await expect(page.getByText("SUM(s.net_amount)", { exact: true })).toBeVisible();
        await check(page, `${size}-${style}-evidence`);
        await page.keyboard.press("Escape");
        await page.keyboard.press("Control+k");
        await expect(page.getByRole("dialog", { name: "Conversations" }).getByText("Orders in week 1", { exact: true })).toBeVisible();
        await check(page, `${size}-${style}-drawer`);
        await page.getByRole("button", { name: "Open full history" }).click();
        await expect(page.getByRole("heading", { level: 1, name: "Conversations" })).toBeVisible();
        await expect(page.getByText("Orders in week 1", { exact: true })).toBeVisible();
        await check(page, `${size}-${style}-conversations`);
      });
      test("Home", async ({ page }) => {
        await page.goto("/#home");
        await expect(page.getByRole("heading", { name: "Region: North" })).toBeVisible();
        await expect(page.getByText("Triggered")).toBeVisible();
        await page.waitForTimeout(900);
        await check(page, `${size}-${style}-home`);
        await page.getByRole("button", { name: "Columns" }).click();
        await page.getByRole("button", { name: /^Online/ }).click();
        await page.waitForTimeout(500);
        await page.screenshot({ path: `test-results/shots/${size}-${style}-home-columns.png` });
      });
      test("watchlist", async ({ page }) => {
        await page.goto("/#watch");
        await expect(page.getByText("Triggered")).toBeVisible();
        await page.waitForTimeout(400);
        await check(page, `${size}-${style}-watch`);
        await page.getByRole("button", { name: "New rule" }).click();
        await check(page, `${size}-${style}-watch-rule`);
      });
      test("dashboards", async ({ page }) => {
        await page.goto("/#boards");
        await expect(page.getByRole("button", { name: "Regional reach", exact: true })).toBeVisible();
        await page.waitForTimeout(400);
        const cut = await page.locator('button[aria-label^="Preview "] b').evaluateAll((all) =>
          all.filter((b) => b.getBoundingClientRect().right > (b.closest("button > span")?.getBoundingClientRect().right ?? 0)).length);
        expect(cut, "each amount is inside its preview").toBe(0);
        await check(page, `${size}-${style}-boards`);
        await page.goto("/#board/b-1");
        const titles = page.locator("main h3");
        await expect(titles).toHaveText(["Net sales by region", "Net sales by month", "Regions by net sales"]);
        await page.waitForTimeout(400);
        await check(page, `${size}-${style}-board`);
        await page.goto("/#board/b-1/edit=1");
        await expect(page.getByLabel("Dashboard title")).toBeVisible();
        if (size === "desktop") {
          await titles.nth(0).dragTo(titles.nth(1));
          await expect(titles).toHaveText(["Net sales by month", "Net sales by region", "Regions by net sales"]);
          await expect(page.getByText("Studio · Saves automatically")).toBeVisible();
        }
        await check(page, `${size}-${style}-studio`);
      });
      test("a pin goes to a dashboard", async ({ page }) => {
        await page.goto("/#chat/c-2");
        await page.getByRole("button", { name: /^Pin / }).first().click();
        await expect(page.getByRole("dialog", { name: "Save to dashboard" })).toBeVisible();
        await check(page, `${size}-${style}-save-dialog`);
        await page.getByRole("button", { name: "Save", exact: true }).click();
        await page.getByRole("link", { name: "Open Sales overview" }).click();
        await expect(page.locator("main h3")).toHaveCount(4);
      });
      test("21 cases", async ({ page }) => {
        test.setTimeout(90_000);
        for (const id of cases) {
          await page.goto("/#case/" + id);
          await expect(page.getByText(/^Preview case \d+ of 21$/)).toBeVisible();
          await page.waitForTimeout(150);
          await check(page, `${size}-${style}-case-${id}`);
        }
      });
      test("pages of later steps", async ({ page }) => {
        for (const id of pages) {
          await page.goto("/#preview/" + id);
          await expect(page.getByText("Preview with sample data")).toBeVisible();
          await page.waitForTimeout(150);
          await check(page, `${size}-${style}-page-${id}`);
        }
      });
    });
  }

test("the page has an icon", async ({ page, request }) => {
  await page.goto("/");
  const icon = await page.locator('link[rel="icon"]').getAttribute("href");
  expect((await request.get(icon ?? "/none")).headers()["content-type"]).toContain("image/svg+xml");
});

test("token screen", async ({ page }) => {
  await page.setViewportSize(sizes.phone);
  await page.goto("/?token=ask#ask");
  await expect(page.getByRole("dialog", { name: "Paste your access token" })).toBeVisible();
  await expect(page.getByLabel("Access token", { exact: true })).toBeFocused();
  await page.keyboard.press("Escape");
  await page.keyboard.press("Escape");
  await expect(page.getByRole("dialog")).toBeVisible();
  await check(page, "phone-token");
  await page.getByLabel("Access token", { exact: true }).fill("mock-token");
  await page.keyboard.press("Enter");
  await expect(page.getByRole("heading", { name: "What would you like to know?" })).toBeVisible();
});
