import { defineConfig, devices } from "@playwright/test";

export default defineConfig({
  testDir: "./tests/registration",
  forbidOnly: !!process.env.CI,
  workers: 1,
  use: {
    ...devices["Desktop Chrome"],
    viewport: { width: 390, height: 844 },
    baseURL: "https://studgroup.test:8443",
    ignoreHTTPSErrors: true,
    video: "on",
    launchOptions: {
      args: [
        "--no-proxy-server",
        "--host-resolver-rules=MAP studgroup.test 127.0.0.1",
      ],
    },
  },
});
