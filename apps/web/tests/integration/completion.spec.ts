import { expect, test } from "@playwright/test";

test.use({
  viewport: { width: 390, height: 844 },
  video: "on",
});

const route = "/tests/integration/completion.html?state=";

test("Registration UI completion — installation and explicit check", async ({
  page,
}, testInfo) => {
  await page.goto(route + "install");
  await expect(page.getByRole("heading", { name: "Шаг 4" })).toBeVisible();
  await page.screenshot({ path: testInfo.outputPath("01-install.png") });
  await page.getByRole("button", { name: "Открыть Telegram" }).click();
  await expect(page.getByTestId("completion-fixture")).toHaveAttribute(
    "data-action",
    "telegram",
  );
  await page.getByRole("button", { name: /Я уже добавил/ }).click();
  await expect(page.getByRole("heading", { name: "Шаг 5" })).toBeVisible();
  await expect(page.locator("canvas")).toBeVisible();
  await expect(page.getByText("Бот добавлен")).toHaveCount(0);
  await page.screenshot({ path: testInfo.outputPath("02-checking.png") });
  await page.goto(route + "connected");
  await expect(page.getByText("Бот добавлен")).toBeVisible();
  await page.screenshot({ path: testInfo.outputPath("03-connected.png") });
  await page.getByRole("button", { name: "Продолжить" }).click();
  await expect(page.getByTestId("completion-fixture")).toHaveAttribute(
    "data-action",
    "continue",
  );
});

test("Registration UI completion — existing group never installs", async ({
  page,
}, testInfo) => {
  await page.goto(route + "membership");
  await expect(page.getByRole("button", { name: "Открыть Telegram" })).toHaveCount(
    0,
  );
  await page.screenshot({ path: testInfo.outputPath("04-membership.png") });
  await page.getByRole("button", { name: "Проверить членство" }).click();
  await expect(page.getByText("Проверяем ваше членство в чате")).toBeVisible();
  await page.goto(route + "not-member");
  await expect(page.getByRole("alert")).toBeVisible();
  await expect(page.getByRole("button", { name: "Открыть Telegram" })).toHaveCount(
    0,
  );
  await page.getByRole("button", { name: "Повторить проверку" }).click();
  await expect(page.getByText("Проверяем ваше членство в чате")).toBeVisible();
  await page.goto(route + "member-confirmed");
  await expect(page.getByText("Членство подтверждено")).toBeVisible();
});

test("Registration UI completion — errors and retry", async ({
  page,
}, testInfo) => {
  for (const scenario of ["permissions", "network", "missing"]) {
    await page.goto(route + scenario);
    await expect(page.getByRole("alert")).toBeVisible();
    await expect(page.getByText("Бот добавлен")).toHaveCount(0);
    if (scenario === "permissions") {
      await page.screenshot({ path: testInfo.outputPath("05-permissions.png") });
    }
    await page.getByRole("button", { name: "Повторить проверку" }).click();
    await expect(page.getByText("Проверка…")).toBeVisible();
  }
  await page.goto(route + "opening");
  await expect(page.getByRole("button", { name: /Открываем/ })).toBeDisabled();
  await page.goto(route + "open-error");
  await expect(page.getByRole("alert")).toBeVisible();
  await page.goto(route + "prep-error");
  await page.getByRole("button", { name: "Повторить подготовку" }).click();
  await expect(page.getByTestId("completion-fixture")).toHaveAttribute(
    "data-action",
    "retry",
  );
});

test("Registration UI completion — readiness is not inferred", async ({
  page,
}, testInfo) => {
  await page.goto(route + "preparing");
  await expect(page.getByText("Загрузка расписания")).toBeVisible();
  await page.screenshot({ path: testInfo.outputPath("06-preparing.png") });
  await page.goto(route + "all-tasks");
  await expect(page.getByRole("button", { name: "Открыть приложение" })).toHaveCount(
    0,
  );
  await expect(page.getByText("Всё готово")).toHaveCount(0);
  await page.goto(route + "ready");
  await expect(page.getByRole("heading", { name: "Всё готово" })).toBeVisible();
  await expect(page.getByText(/\d+%/)).toHaveCount(0);
  await page.screenshot({ path: testInfo.outputPath("07-ready.png") });
  await page.getByRole("button", { name: "Открыть приложение" }).click();
  await expect(page.getByTestId("completion-fixture")).toHaveAttribute(
    "data-action",
    "enter",
  );
});

test("Registration UI completion — compact viewport and reduced motion", async ({
  page,
}, testInfo) => {
  await page.setViewportSize({ width: 320, height: 480 });
  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.goto(route + "install");
  await expect(page.getByRole("button", { name: /Я уже добавил/ })).toBeVisible();
  await page.getByRole("button", { name: /Я уже добавил/ }).focus();
  await expect(page.getByRole("button", { name: /Я уже добавил/ })).toBeFocused();
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= window.innerWidth,
    ),
  ).toBe(true);
  await page.screenshot({ path: testInfo.outputPath("08-compact.png") });
  await page.goto(route + "checking");
  await expect(page.locator("canvas")).toBeVisible();
});
