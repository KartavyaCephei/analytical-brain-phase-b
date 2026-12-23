import { expect, test } from "@playwright/test";

test.use({ viewport: { width: 1024, height: 850 } });

test("phone table keeps the name and counts separate inside its own scroll area", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 850 });
  await page.goto("/onboarding/choose-data?stage=review_1");
  const table = page.getByRole("table").first();
  await expect(table).toBeVisible();
  expect((await table.boundingBox())?.width).toBeGreaterThan(600);
  expect((await table.locator("..").boundingBox())?.width).toBeLessThan(390);
  await expect(table.locator("..")).toHaveCSS("overflow-x", "auto");
});

test("the review dial follows keyboard confirmation", async ({ page }) => {
  await page.goto("/onboarding/check-understanding?stage=review_2");
  const dial = page.locator('[data-motion="observatory"]');
  await expect(dial).toContainText("1 / 11");
  await page.keyboard.press("c");
  await expect(dial).toContainText("2 / 11");
  await expect(page.getByText("Item 2 of 11")).toBeVisible();
});

for (const [route, stage, artwork] of [
  ["company", "company", "loom"],
  ["connect", "connection", "observatory"],
  ["choose-data", "review_1", "loom"],
  ["working", "understanding", "agents"],
  ["check-understanding", "review_2", "observatory"],
  ["confirm-logic", "review_3", "observatory"],
  ["check-numbers", "validating", "observatory"],
  ["ready", "published", "loom"],
] as const) {
  test(`${route} presents its motion and keeps navigation accessible`, async ({ page }) => {
    const playback = route === "working" ? "&demo=live" : "";
    await page.goto(`/onboarding/${route}?stage=${stage}${playback}`);
    if (route === "working") await expect(page.locator('main [data-motion="loom"]')).toHaveCount(0);
    await expect(page.locator(`main [data-motion="${artwork}"]`).first()).toBeVisible();
    await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
    const art = page.locator("main [data-scene]").first();
    await expect(art).toHaveAttribute("data-scene", route);
    expect((await art.boundingBox())?.x).toBeLessThan(300);
    const loop = art.locator("[data-loop]").first();
    await expect(loop).toHaveCSS("animation-iteration-count", "infinite");
    await page.getByRole("button", { name: "Pause illustrations" }).click();
    await expect(loop).toHaveCSS("animation-play-state", "paused");
    if (artwork === "observatory") {
      const center = await art.boundingBox();
      const ring = await loop.locator("ellipse").first().boundingBox();
      if (!center || !ring) throw new Error("Missing globe");
      expect(Math.abs(center.x + center.width / 2 - ring.x - ring.width / 2)).toBeLessThan(2);
      expect(Math.abs(center.y + center.height / 2 - ring.y - ring.height / 2)).toBeLessThan(2);
    }
    await page.getByRole("button", { name: "Resume illustrations" }).click();
    await expect(loop).toHaveCSS("animation-play-state", "running");
    await page.getByRole("button", { name: /Onboarding progress/ }).click();
    await expect(page.getByRole("navigation", { name: "Onboarding steps" })).toBeVisible();
    await page.keyboard.press("Escape");
    await expect(page.getByRole("button", { name: /Onboarding progress/ })).toBeFocused();
    await page.emulateMedia({ reducedMotion: "reduce" });
    await expect(loop).toHaveCSS("animation-name", "none");
    await expect(page.locator("main [data-motion] svg").first()).toHaveCSS("animation-name", "none");
  });
}
