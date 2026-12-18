import { expect, test } from "@playwright/test";

test("Telegram SDK initializes and releases browser-visible resources", async ({
  page,
}) => {
  await page.goto("/");
  const result = await page.evaluate(async () => {
    const path = "/tests/integration/telegram-host.ts";
    const { exerciseTelegramHost } = (await import(
      path
    )) as typeof import("./telegram-host");
    return exerciseTelegramHost();
  });
  expect(result).toMatchObject({
    result: "ready",
    kind: "telegram",
    proofAvailable: true,
    before: { theme: "#112233", height: "600px", safeTop: "12px" },
    after: { theme: "", height: "", safeTop: "" },
    proofCleared: true,
    browserDisposals: 1,
  });
  expect(result.calls).toContain("web_app_ready");
  expect(result.launchCacheBeforeMount).toBe(true);
  expect(
    result.storageAudit.some(
      (item) => item.key === "tapps/launchParams" || item.launchCache,
    ),
  ).toBe(false);
});

test("Telegram SDK: desktop missing viewport reply preserves launch proof", async ({
  page,
}) => {
  await page.goto("/");
  const result = await page.evaluate(async () => {
    const path = "/tests/integration/telegram-host.ts";
    const { exerciseTelegramHost } = (await import(
      path
    )) as typeof import("./telegram-host");
    return exerciseTelegramHost(true);
  });
  expect(result).toMatchObject({
    result: "ready",
    kind: "telegram",
    proofAvailable: true,
    proofCleared: true,
  });
  expect(
    result.storageAudit.some(
      (item) => item.key === "tapps/launchParams" || item.launchCache,
    ),
  ).toBe(false);
});
