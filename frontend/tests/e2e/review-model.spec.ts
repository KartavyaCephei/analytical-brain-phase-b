import { expect, test, type Page } from "@playwright/test";

/**
 * Screen 5 (Confirm your business logic, Review 3) and B3.7 (How tables connect, Levels)
 * in a real browser, against the mock API (MSW, mock mode). Screenshots of every state go
 * to test-results/screenshots at 1440px and 1024px.
 */

const WIDTHS = [1440, 1024] as const;
const SCREEN = "/onboarding/confirm-logic";

async function shot(page: Page, width: number, name: string, fullPage = false) {
  await page.screenshot({ path: `test-results/screenshots/${String(width)}-5-${name}.png`, fullPage });
}

async function openScreen(page: Page, query = "") {
  await page.goto(`/?stage=review_3${query}`);
  await expect(page.getByRole("heading", { level: 1, name: "Confirm your business logic" })).toBeVisible();
  await expect(page).toHaveURL(SCREEN);
}

async function openTab(page: Page, name: RegExp) {
  const tabs = page.getByRole("tablist", { name: "Business logic sections" });
  // The screen opens in the guided review (or in the tabs, when nothing needs this user).
  await expect(tabs.or(page.getByRole("button", { name: "Browse all" }))).toBeVisible();
  if (!(await tabs.isVisible())) await page.getByRole("button", { name: "Browse all" }).click();
  await page.getByRole("tablist", { name: "Business logic sections" }).getByRole("tab", { name }).click();
  await expect(page.getByRole("tabpanel")).toBeVisible();
}

for (const width of WIDTHS) {
  test.describe(`at ${String(width)}px`, () => {
    test.use({ viewport: { width, height: 900 } });

    test("every tab, the metric details and the submit reason", async ({ page }) => {
      await openScreen(page);
      await expect(page.getByText("9 questions · 6 metrics ready to check")).toBeVisible();
      await openTab(page, /^Metrics/);
      const panel = page.getByRole("tabpanel");
      await expect(panel.getByRole("row", { name: /Achievement %/ })).toContainText("Never add up");
      await expect(page.getByRole("button", { name: "Confirm and check numbers" })).toBeDisabled();
      await expect(page.getByText("21 items still need you")).toBeVisible();
      await shot(page, width, "metrics");
      await shot(page, width, "metrics-full", true);

      await panel.getByRole("button", { name: "Achievement %", exact: true }).click();
      const details = page.getByRole("dialog", { name: "Achievement %" });
      await expect(details.getByText("Higher is better")).toBeVisible();
      await shot(page, width, "metric-details");
      await page.keyboard.press("Escape");
      await expect(details).toBeHidden();

      await openTab(page, /^Business rules/);
      await expect(panel.getByText("Excludes 3% of rows in Tertiary Scans")).toBeVisible();
      await shot(page, width, "rules");

      await openTab(page, /^Levels/);
      const chain = panel.getByRole("article", { name: "Sales team" });
      await expect(chain.getByRole("listitem")).toHaveText(["Zone head", "Area sales manager", "Sales executive"]);
      await shot(page, width, "levels");
      await chain.getByRole("button", { name: "Edit Sales team" }).click();
      await shot(page, width, "levels-edit");
      await chain.getByRole("button", { name: "Move Sales executive up" }).click();
      await chain.getByRole("button", { name: "Save levels" }).click();
      await expect(chain.getByRole("listitem")).toHaveText(["Zone head", "Sales executive", "Area sales manager"]);
      await expect(chain.getByText("Your changes to these levels are saved.")).toBeVisible();
      await shot(page, width, "levels-saved");

      await openTab(page, /^Questions/);
      await expect(panel.getByRole("article", { name: "When is a retailer “active”?" })).toBeVisible();
      await openTab(page, /^What drives your numbers/);
      await expect(panel.getByRole("article", { name: "Primary Sales Value" })).toBeVisible();
    });

    test("how tables connect: diagram, choosing a line, list and the risk actions", async ({ page }) => {
      await openScreen(page);
      await openTab(page, /^How tables connect/);
      const panel = page.getByRole("tabpanel");
      const diagram = panel.getByRole("figure", { name: /How your tables connect/ });
      await expect(diagram).toBeVisible();
      await expect(diagram.getByText("Sales Orders", { exact: true })).toBeVisible();
      await expect(diagram.getByRole("button", { name: /Sales Orders → Region Targets/ })).toContainText("Double counting risk");
      const risk = panel.getByRole("article", { name: "Sales Orders → Region Targets" });
      await expect(risk).toContainText(
        "One sale matches several target rows. Totals would be counted twice. We'll keep these separate unless you tell us otherwise.",
      );
      await shot(page, width, "joins-diagram");
      await shot(page, width, "joins-diagram-full", true);

      // Keyboard: the line's words are a button; choosing it shows that connection.
      await diagram.getByRole("button", { name: /Tertiary Scans → Retailers/ }).focus();
      await page.keyboard.press("Enter");
      await expect(panel.getByRole("article", { name: "Tertiary Scans → Retailers" })).toContainText("99% of Tertiary Scans rows match Retailers.");
      await shot(page, width, "joins-selected", true);

      await risk.getByRole("button", { name: "Keep separate" }).click();
      await expect(risk.getByText("Confirmed")).toBeVisible();
      await risk.getByRole("button", { name: "Undo Sales Orders → Region Targets" }).click();
      await expect(risk.getByText("Needs you")).toBeVisible();

      await panel.getByRole("radio", { name: "List" }).click();
      const table = panel.getByRole("table", { name: "How tables connect" });
      await expect(table.getByRole("row")).toHaveCount(8);
      await expect(table.getByRole("row", { name: /Sales Orders → Region Targets/ })).toContainText("Double counting risk");
      await shot(page, width, "joins-list");
    });

    test("roles: technical names for the data team only", async ({ page }) => {
      await openScreen(page, "&role=business_reviewer");
      await openTab(page, /^Metrics/);
      const panel = page.getByRole("tabpanel");
      await expect(panel.getByRole("row", { name: /Primary Sales Value/ })).toBeVisible();
      await expect(panel.getByText("sales_value", { exact: true })).toHaveCount(0);
      await expect(panel.getByRole("button", { name: "Create a metric" })).toBeVisible();
      await shot(page, width, "business-reviewer");

      await openScreen(page, "&role=data_owner");
      await openTab(page, /^Metrics/);
      await expect(page.getByRole("tabpanel").getByText("sales_value", { exact: true })).toBeVisible();
      await expect(page.getByText("Your role can view the business logic but not change it.")).toBeVisible();
      await expect(page.getByRole("button", { name: "Create a metric" })).toHaveCount(0);
      await shot(page, width, "data-owner");
    });

    test("empty and error states", async ({ page }) => {
      await openScreen(page, "&model=empty&cards=empty");
      await openTab(page, /^Questions/);
      await expect(page.getByText(/We have no questions for you/)).toBeVisible();
      await openTab(page, /^Metrics/);
      await expect(page.getByText("No metrics yet. Create the first one.")).toBeVisible();
      await shot(page, width, "empty-metrics");
      await openTab(page, /^How tables connect/);
      await expect(page.getByText("We didn't find any connections between your tables.")).toBeVisible();
      await shot(page, width, "empty-joins");

      await openScreen(page, "&model=error");
      await openTab(page, /^Metrics/);
      const alert = page.getByRole("alert");
      await expect(alert).toContainText("We couldn't load your metrics.");
      await expect(alert.getByRole("button", { name: "Retry" })).toBeVisible();
      await shot(page, width, "error");
    });

    test("tabs work with the keyboard", async ({ page }) => {
      await openScreen(page);
      await openTab(page, /^Metrics/);
      const tabs = page.getByRole("tablist", { name: "Business logic sections" });
      await tabs.getByRole("tab", { name: /^Metrics/ }).focus();
      await page.keyboard.press("ArrowRight");
      await page.keyboard.press("ArrowRight");
      await expect(tabs.getByRole("tab", { name: /^How tables connect/ })).toHaveAttribute("aria-selected", "true");
      await expect(tabs.getByRole("tab", { name: /^How tables connect/ })).toBeFocused();
    });
  });
}
