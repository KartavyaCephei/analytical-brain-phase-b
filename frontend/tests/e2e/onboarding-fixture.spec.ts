import { expect, test } from "@playwright/test";

const connection = process.env.ONBOARDING_FIXTURE_CONNECTION;
test.skip(!connection, "Run from the isolated backend fixture");

test("two fixture tables onboard and publish in Chromium", async ({ page }) => {
  const db = JSON.parse(connection ?? "{}") as {
    host: string; port: number; db: string; user: string; password: string;
  };
  const heading = (name: string | RegExp) => page.getByRole("heading", { name, level: 1 });
  const button = (name: string) => page.getByRole("button", { name, exact: true });
  async function submit(name: string) {
    await button(name).click();
    await page.getByRole("dialog", { name: "Submit your review?" })
      .getByRole("button", { name: "Submit", exact: true }).click();
  }
  async function answerCards(submitLabel: string) {
    const primary = page.getByRole("button", { name: /^(Confirm and next|Fix it and next|Leave it|Next)$/ });
    await expect(primary.first()).toBeVisible();
    for (let count = 0; count < 30 && !(await button(submitLabel).isEnabled()); count++) {
      const actionable = primary.and(page.locator("button:enabled"));
      const rest = button("Review the rest");
      if (!(await actionable.first().isVisible()) && await rest.isVisible()) {
        await rest.click();
        const drivers = page.getByRole("tab", { name: /What drives your numbers/ });
        await drivers.click();
        const driverActions = page.getByRole("button", { name: /^Confirm what drives/ });
        await expect(driverActions.first()).toBeVisible();
        const count = await driverActions.count();
        for (let index = 0; index < count; index++) {
          const saved = page.waitForResponse((response) =>
            response.request().method() === "PATCH" && new URL(response.url()).pathname.startsWith("/api/cards/"),
          );
          await driverActions.first().click();
          expect((await saved).ok()).toBe(true);
        }
        break;
      }
      await expect(actionable.first()).toBeVisible();
      if (await actionable.first().textContent() === "Next") {
        await actionable.first().click();
        continue;
      }
      const saved = page.waitForResponse((response) =>
        response.request().method() === "PATCH" && new URL(response.url()).pathname.startsWith("/api/cards/"), { timeout: 10_000 });
      await actionable.first().click();
      expect((await saved).ok()).toBe(true);
    }
    await expect(button(submitLabel)).toBeEnabled();
  }

  await page.clock.setFixedTime(new Date("2026-12-18T12:00:00Z"));
  await page.goto("/");
  await expect(heading("Set up your analytics")).toBeVisible();
  await page.getByLabel(/Company name/).fill("Acme Cables");
  await page.getByLabel(/Company website/).fill("acme-cables.example");
  await button("Continue").click();
  await expect(heading("Connect your database")).toBeVisible();
  await page.getByLabel(/^Host/).fill(db.host);
  await page.getByLabel(/^Port/).fill(String(db.port));
  await page.getByLabel(/^Database(?! type)/).fill(db.db);
  await page.getByLabel(/^Username/).fill(db.user);
  await page.getByLabel(/^Password/).fill(db.password);
  await button("Test and connect").click();
  await expect(page.getByText("Read-only access confirmed", { exact: true })).toBeVisible();
  await expect(heading("Choose your data")).toBeVisible({ timeout: 60_000 });
  const allTables = button("Show all tables");
  if (await allTables.isVisible()) await allTables.click();
  const tables = page.getByRole("checkbox", { name: /^Use / });
  await expect(tables.first()).toBeVisible();
  for (const checkbox of await tables.all()) {
    const name = await checkbox.getAttribute("aria-label");
    const keep = name === "Use sales_orders" || name === "Use products";
    if (keep !== await checkbox.isChecked()) {
      const saved = page.waitForResponse((response) =>
        response.url().endsWith("/catalog/selection") && response.request().method() === "PATCH", { timeout: 10_000 });
      await checkbox.setChecked(keep, { timeout: 10_000 });
      expect((await saved).ok()).toBe(true);
    }
  }
  await expect(page.getByRole("checkbox", { name: "Use sales_orders" })).toBeChecked();
  await expect(page.getByRole("checkbox", { name: "Use products" })).toBeChecked();
  await expect(page.getByRole("checkbox", { name: /^Use /, checked: true })).toHaveCount(2);
  await page.getByRole("button", { name: /Use these tables/ }).click();
  await expect(heading("Check our understanding")).toBeVisible({ timeout: 90_000 });
  await answerCards("Confirm and continue");
  await submit("Confirm and continue");
  await expect(heading("Confirm your business logic")).toBeVisible({ timeout: 90_000 });
  await answerCards("Confirm and check numbers");
  await submit("Confirm and check numbers");
  await expect(heading("Check the numbers")).toBeVisible();

  // Expected values from the fixture generator for September, October and November.
  const totals = new Map<string, number>();
  for (let i = 1; i <= 2400; i++) {
    const month = new Date(Date.UTC(2026, 5, 1 + (i - 1) % 183)).toISOString().slice(0, 7);
    totals.set(month, (totals.get(month) ?? 0) + (i % 7 + 1) * (500 + (i % 20) * 25));
  }
  for (const [i, month] of ["2026-09", "2026-10", "2026-11"].entries()) {
    const row = String(i + 1);
    await page.getByLabel("Metric " + row).selectOption({ label: "Trusted Sales" });
    await page.getByLabel("Period " + row).selectOption(month);
    await page.getByLabel("Your number " + row).fill(String(totals.get(month)));
  }
  await button("Check numbers").click();
  await expect(button("Publish")).toBeEnabled({ timeout: 45_000 });
  await button("Publish").click();
  await expect(heading(/You're ready/)).toBeVisible({ timeout: 90_000 });
  await expect(page).toHaveURL("/onboarding/ready");
});
