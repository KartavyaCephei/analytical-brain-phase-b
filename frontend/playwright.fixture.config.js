import { defineConfig, devices } from "@playwright/test";

export default defineConfig({
  testDir: "./tests/e2e",
  testMatch: "onboarding-fixture.spec.ts",
  timeout: 240_000,
  reporter: "list",
  use: {
    ...devices["Desktop Chrome"],
    actionTimeout: 10_000,
    baseURL: "http://localhost:5173",
    launchOptions: process.env.FIXTURE_CHROMIUM
      ? { executablePath: process.env.FIXTURE_CHROMIUM }
      : {},
  },
  webServer: {
    command: "npm run dev -- --host localhost",
    url: "http://localhost:5173",
    reuseExistingServer: false,
  },
});
