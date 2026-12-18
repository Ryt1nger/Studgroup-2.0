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
    const animations = element
      .getAnimations({ subtree: true })
      .filter((a) => a.effect?.getTiming().iterations !== Infinity);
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
  await expect(page.getByRole("heading", { name: "Шаг 4" })).toBeVisible();
  await expect(page.locator("canvas")).toBeVisible();
  await expect(page.getByText("Бот добавлен")).toHaveCount(0);
  await capture(page, info, "02-checking.png");
  await scenario(page, "confirm-chat");
  const selectedChat = page.getByText("Выбранный чат", { exact: true });
  await expect(selectedChat).toBeVisible();
  await capture(page, info, "10-confirm-chat.png");
  await page.getByRole("button", { name: "Подтвердить чат" }).click();
  await expect(fixture).toHaveAttribute("data-action", "confirm-chat");
  await expect(page.getByText("Бот добавлен")).toHaveCount(0);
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
  const opening = page.getByRole("button", { name: "Открыть Telegram" });
  await expect(opening).toBeDisabled();
  await expect(page.locator(".completion-preparation")).toHaveCount(0);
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
  const enter = page.getByRole("button", { name: "Перейти в приложение" });
  await expect(enter).toHaveCount(0);
  await expect(page.getByText("Всё готово")).toHaveCount(0);
  await scenario(page, "ready");
  await expect(page.getByText("Всё готово")).toBeVisible();
  await expect(page.locator("canvas")).toHaveAttribute("data-percent", "100");
  await expect(page.locator(".completion-ring")).toHaveCount(0);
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

test("Registration UI completion chat choice", async ({ page }, info) => {
  await page.goto(route + "confirm-chat");
  const fixture = page.getByTestId("completion-fixture");
  const confirm = page.getByRole("button", { name: "Подтвердить чат" });
  const cancel = page.getByRole("button", { name: "Отменить выбор" });
  const title = page.getByText("Бизнес-информатика • Учебная группа");
  await expect(title).toBeVisible();
  await expect(page.getByRole("heading", { name: "Шаг 4" })).toBeVisible();
  await confirm.click();
  await expect(fixture).toHaveAttribute("data-action", "confirm-chat");
  await expect(cancel).toBeDisabled();
  const confirming = page.getByRole("button", { name: "Подтверждаем…" });
  await expect(confirming).toBeDisabled();
  await expect(page.getByText("Бот добавлен")).toHaveCount(0);
  await expect(page.getByText("Всё готово")).toHaveCount(0);
  await scenario(page, "confirm-error");
  await expect(page.getByRole("alert")).toBeVisible();
  await expect(confirm).toBeEnabled();
  await cancel.click();
  await expect(fixture).toHaveAttribute("data-action", "cancel-chat");
  await expect(confirm).toBeDisabled();
  await expect(page.getByRole("button", { name: "Отменяем…" })).toBeDisabled();
  await scenario(page, "install");
  await expect(title).toHaveCount(0);
  await expect(page.getByRole("heading", { name: "Шаг 4" })).toBeVisible();
  await scenario(page, "empty-title");
  await expect(confirm).toBeDisabled();
  await expect(cancel).toBeEnabled();
  await scenario(page, "long-title");
  await page.setViewportSize({ width: 320, height: 480 });
  await page.emulateMedia({ reducedMotion: "reduce" });
  await expect(page.getByText("<тест>", { exact: false })).toBeVisible();
  await expect(confirm).toBeVisible();
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= window.innerWidth,
    ),
  ).toBe(true);
  await capture(page, info, "13-long-chat-title.png");
});

test("Registration UI completion expired attempt", async ({ page }, info) => {
  await page.goto(route + "confirm-chat");
  const confirm = page.getByRole("button", { name: "Подтвердить чат" });
  await confirm.click();
  await scenario(page, "expired");
  const selectedChat = page.getByText("Выбранный чат", { exact: true });
  await expect(page.getByText("Время подключения истекло")).toBeVisible();
  await expect(confirm).toHaveCount(0);
  await expect(selectedChat).toHaveCount(0);
  await expect(page.getByText("Всё готово")).toHaveCount(0);
  await capture(page, info, "11-expired.png");
  const restart = page.getByRole("button", { name: "Начать заново" });
  await restart.click();
  const fixture = page.getByTestId("completion-fixture");
  await expect(fixture).toHaveAttribute("data-action", "restart");
  await expect(page.getByRole("button", { name: "Начинаем…" })).toBeDisabled();
  await scenario(page, "expired-error");
  await expect(page.getByRole("alert")).toBeVisible();
  await expect(restart).toBeEnabled();
  await restart.click();
  await scenario(page, "install");
  await expect(page.getByRole("heading", { name: "Шаг 4" })).toBeVisible();
  await expect(selectedChat).toHaveCount(0);
});

test("Registration UI completion waiting", async ({ page }, info) => {
  await page.goto(route + "waiting");
  const telegram = page.getByRole("button", { name: "Открыть Telegram" });
  const refresh = page.getByRole("button", { name: "Проверить статус" });
  await expect(page.getByRole("heading", { name: "Шаг 4" })).toBeVisible();
  await expect(page.locator("canvas")).toBeVisible();
  await expect(telegram).toHaveCount(0);
  await capture(page, info, "12-waiting.png");
  await refresh.click();
  await expect(page.getByTestId("completion-fixture")).toHaveAttribute(
    "data-action",
    "refresh",
  );
  await expect(page.getByRole("button", { name: "Проверяем…" })).toBeDisabled();
  await expect(page.getByText("Всё готово")).toHaveCount(0);
  await scenario(page, "waiting-error");
  await expect(page.getByRole("alert")).toBeVisible();
  await expect(refresh).toBeEnabled();
  await refresh.click();
  await scenario(page, "membership");
  await expect(telegram).toHaveCount(0);
  await page.getByRole("button", { name: "Проверить членство" }).click();
  await expect(page.getByText("Проверяем ваше членство в чате")).toBeVisible();
  await expect(page.getByText("Членство подтверждено")).toHaveCount(0);
});
