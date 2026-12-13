import { expect, test, type Page, type TestInfo } from "@playwright/test";

test.use({
  viewport: { width: 390, height: 844 },
  video: "on",
});

const route = "/tests/integration/completion.html?state=";

async function scenario(page: Page, name: string) {
  await page.evaluate((detail) => {
    window.dispatchEvent(new CustomEvent("completion-scenario", { detail }));
  }, name);
}

async function capture(page: Page, info: TestInfo, file: string) {
  // For review evidence only: let the entry animation settle before capturing.
  await page.locator(".reg-content").evaluate(async (element) => {
    const animations = element.getAnimations({ subtree: true });
    await Promise.all(animations.map((animation) => animation.finished));
  });
  await page.screenshot({ path: info.outputPath(file) });
}

test("Registration UI completion install", async ({ page }, info) => {
  await page.goto(route + "install");
  await expect(page.getByRole("heading", { name: "Шаг 4" })).toBeVisible();
  await capture(page, info, "01-install.png");
  await page.getByRole("button", { name: "Открыть Telegram" }).click();
  const fixture = page.getByTestId("completion-fixture");
  await expect(fixture).toHaveAttribute("data-action", "telegram");
  await page.getByRole("button", { name: /Я уже добавил/ }).click();
  await expect(page.getByRole("heading", { name: "Шаг 5" })).toBeVisible();
  await expect(page.locator("canvas")).toBeVisible();
  await expect(page.getByText("Бот добавлен")).toHaveCount(0);
  await capture(page, info, "02-checking.png");
  await scenario(page, "connected");
  await expect(page.getByText("Бот добавлен")).toBeVisible();
  await capture(page, info, "03-connected.png");
  await page.getByRole("button", { name: "Продолжить" }).click();
  await expect(fixture).toHaveAttribute("data-action", "continue");
  await scenario(page, "preparing");
  await expect(page.getByText("Загрузка расписания")).toBeVisible();
  await capture(page, info, "06-preparing.png");
  await scenario(page, "ready");
  await expect(page.getByText("Всё готово")).toBeVisible();
  await capture(page, info, "07-ready.png");
});

test("Registration UI completion membership", async ({ page }, info) => {
  await page.goto(route + "membership");
  const telegram = page.getByRole("button", { name: "Открыть Telegram" });
  await expect(telegram).toHaveCount(0);
  await capture(page, info, "04-membership.png");
  await page.getByRole("button", { name: "Проверить членство" }).click();
  const checking = page.getByText("Проверяем ваше членство в чате");
  await expect(checking).toBeVisible();
  await scenario(page, "not-member");
  await expect(page.getByRole("alert")).toBeVisible();
  await expect(telegram).toHaveCount(0);
  await page.getByRole("button", { name: "Повторить проверку" }).click();
  await expect(checking).toBeVisible();
  await scenario(page, "member-confirmed");
  await expect(page.getByText("Членство подтверждено")).toBeVisible();
  await capture(page, info, "09-member-confirmed.png");
});

test("Registration UI completion errors", async ({ page }, info) => {
  await page.goto(route + "permissions");
  await expect(page.getByRole("alert")).toBeVisible();
  await capture(page, info, "05-permissions.png");
  for (const name of ["permissions", "network", "missing"]) {
    await scenario(page, name);
    await expect(page.getByRole("alert")).toBeVisible();
    await expect(page.getByText("Бот добавлен")).toHaveCount(0);
    await page.getByRole("button", { name: "Повторить проверку" }).click();
    await expect(page.getByText("Проверка…")).toBeVisible();
  }
  await scenario(page, "opening");
  const opening = page.getByRole("button", { name: /Открываем/ });
  await expect(opening).toBeDisabled();
  await scenario(page, "open-error");
  await expect(page.getByRole("alert")).toBeVisible();
  await scenario(page, "prep-error");
  await page.getByRole("button", { name: "Повторить подготовку" }).click();
  await expect(page.getByTestId("completion-fixture")).toHaveAttribute(
    "data-action",
    "retry",
  );
});

test("Registration UI completion readiness", async ({ page }) => {
  await page.goto(route + "all-tasks");
  await expect(page.getByText("Загрузка расписания")).toBeVisible();
  const enter = page.getByRole("button", { name: "Открыть приложение" });
  await expect(enter).toHaveCount(0);
  await expect(page.getByText("Всё готово")).toHaveCount(0);
  await scenario(page, "ready");
  await expect(page.getByText("Всё готово")).toBeVisible();
  await expect(page.getByText(/\d+%/)).toHaveCount(0);
  await enter.click();
  await expect(page.getByTestId("completion-fixture")).toHaveAttribute(
    "data-action",
    "enter",
  );
});

test("Registration UI completion compact", async ({ page }, info) => {
  await page.setViewportSize({ width: 320, height: 480 });
  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.goto(route + "install");
  const check = page.getByRole("button", { name: /Я уже добавил/ });
  await expect(check).toBeVisible();
  await check.focus();
  await expect(check).toBeFocused();
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= window.innerWidth,
    ),
  ).toBe(true);
  await capture(page, info, "08-compact.png");
  await check.click();
  await expect(page.locator("canvas")).toBeVisible();
});
