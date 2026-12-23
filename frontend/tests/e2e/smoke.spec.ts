import { expect, test } from "@playwright/test";

test("the onboarding app opens in a browser", async ({ page }) => {
  await page.goto("/");

  await expect(page).toHaveTitle("Onboarding");
  await expect(page.getByRole("heading", { level: 1, name: "Set up your analytics" })).toBeVisible();
});

test("an unknown address shows the not-found page", async ({ page }) => {
  await page.goto("/does-not-exist");

  await expect(page.getByRole("heading", { level: 1, name: "Page not found" })).toBeVisible();
  await page.getByRole("link", { name: "Go to onboarding" }).click();
  await expect(page).toHaveURL(/\/onboarding\/company$/);
  await expect(page.getByRole("heading", { level: 1, name: "Set up your analytics" })).toBeVisible();
});
