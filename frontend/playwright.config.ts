import { defineConfig, devices } from "@playwright/test";

const port = "4173";
// An installed browser in place of the one of Playwright, for example PW_CHANNEL=msedge or chrome.
const channel = process.env.PW_CHANNEL;

export default defineConfig({
  testDir: "./tests/e2e",
  fullyParallel: true,
  workers: 3,
  forbidOnly: Boolean(process.env.CI),
  retries: process.env.CI ? 2 : 0,
  reporter: "list",
  use: {
    baseURL: `http://localhost:${port}`,
    trace: "on-first-retry",
  },
  projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"], ...(channel ? { channel } : {}) } }],
  webServer: {
    // Mock mode: MSW answers the API with realistic data (no backend needed).
    command: `npx tsc -b && npx vite build --mode mocks --outDir dist-mocks && npx vite preview --outDir dist-mocks --port ${port} --strictPort`,
    url: `http://localhost:${port}`,
    reuseExistingServer: !process.env.CI,
    timeout: 120_000,
  },
});
