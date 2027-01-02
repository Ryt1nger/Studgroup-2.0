import { defineConfig, devices } from "@playwright/test";

export default defineConfig({
  testDir: ".",
  testMatch: ["visual-review.spec.ts", "keyboard-viewport.spec.ts"],
  outputDir: "../../test-results/visual-review",
  forbidOnly: !!process.env.CI,
  workers: 1,
  use: {
    ...devices["Desktop Chrome"],
    viewport: { width: 950, height: 900 },
    video: "on",
  },
  projects: [
    { name: "chromium", use: { browserName: "chromium" } },
    { name: "webkit", use: { browserName: "webkit" } },
  ],
});
