import { defineConfig, devices } from "@playwright/test";

export default defineConfig({
  testDir: "./tests/registration",
  forbidOnly: !!process.env.CI,
  workers: 1,
  use: {
    ...devices["Desktop Chrome"],
    viewport: { width: 390, height: 844 },
    baseURL: "https://registration.test:5443",
    ignoreHTTPSErrors: true,
    video: "on",
    launchOptions: {
      args: [
        "--no-proxy-server",
        "--host-resolver-rules=MAP registration.test 127.0.0.1",
      ],
    },
  },
  webServer: {
    command:
      "npm run dev -- --mode registration-test --host 127.0.0.1 --port 5443 --strictPort",
    url: "https://127.0.0.1:5443",
    ignoreHTTPSErrors: true,
    reuseExistingServer: false,
  },
});
