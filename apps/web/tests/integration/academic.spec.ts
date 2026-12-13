import { expect, test } from "@playwright/test";

const fixture = "/tests/integration/academic.html";
test.use({ video: "on" });

test("Registration UI: academic group", async ({ page }, testInfo) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.goto(fixture);
  const group = page.getByRole("textbox", { name: "Номер группы" });
  const next = page.getByRole("button", { name: "Продолжить" });
  await expect(page.getByRole("combobox", { name: "Вуз" })).toHaveValue(
    "РАНХиГС",
  );
  await expect(page.locator("select option")).toHaveCount(1);
  await expect(next).toBeDisabled();
  await group.focus();
  await group.blur();
  await expect(page.getByRole("alert")).toHaveText("Введите номер группы");
  await group.fill("invalid");
  await next.click();
  await expect(page.getByRole("button", { name: "Проверка…" })).toBeDisabled();
  await expect(page.getByRole("alert")).toHaveText("Проверьте номер группы");
  await group.fill("TEST-02");
  await expect(page.getByRole("alert")).toHaveCount(0);
  await page.screenshot({ path: testInfo.outputPath("02-academic-group.png") });
  await next.click();
  await expect(page.getByRole("heading", { name: "Шаг 3" })).toBeVisible();
  await page.getByRole("button", { name: "Назад" }).click();
  await expect(group).toHaveValue("TEST-02");
});

test("Registration UI: university account", async ({ page }, testInfo) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.goto(fixture + "?account&error");
  await expect(page.getByRole("heading", { name: "Шаг 3" })).toBeVisible();
  await page.screenshot({
    path: testInfo.outputPath("03-university-account.png"),
  });
  const login = page.getByRole("textbox", { name: "Логин от СДО" });
  const password = page.getByLabel("Пароль от СДО", { exact: true });
  const next = page.getByRole("button", { name: "Продолжить" });
  await login.fill("synthetic-login");
  await password.fill("synthetic-password");
  await expect(next).toBeDisabled();
  await page.getByRole("button", { name: "Показать пароль" }).click();
  await expect(password).toHaveAttribute("type", "text");
  await page.getByRole("button", { name: "Скрыть пароль" }).click();
  await expect(password).toHaveAttribute("type", "password");
  const checks = page.getByRole("checkbox");
  await expect(checks).toHaveCount(2);
  await expect(checks.nth(0)).not.toBeChecked();
  await expect(checks.nth(1)).not.toBeChecked();
  await expect(checks.nth(0)).toHaveAccessibleName(/Синтетическое/);
  await expect(checks.nth(1)).toHaveAccessibleName(/Синтетическое/);
  await checks.nth(0).check();
  await expect(checks.nth(1)).not.toBeChecked();
  await expect(next).toBeDisabled();
  await checks.nth(0).uncheck();
  await checks.nth(1).check();
  await expect(checks.nth(0)).not.toBeChecked();
  await expect(next).toBeDisabled();
  await checks.nth(0).check();
  await expect(next).toBeEnabled();
  await next.click();
  await expect(
    page.getByRole("button", { name: "Сохранение…" }),
  ).toBeDisabled();
  await expect(page.getByRole("alert")).toContainText(
    "Не удалось сохранить данные",
  );
  await expect(password).toHaveValue("");
  await expect(login).toHaveValue("synthetic-login");
  const retry = page.getByRole("button", { name: "Повторить" });
  await expect(retry).toBeDisabled();
  await password.fill("synthetic-password");
  await retry.click();
  await expect(page.getByRole("status")).toHaveText(
    "Реквизиты сохранены. ЛК не подтверждён.",
  );
  expect(
    await page.evaluate(() => [localStorage.length, sessionStorage.length]),
  ).toEqual([0, 0]);
});

test("Registration UI: academic short viewport", async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 420 });
  await page.goto(fixture + "?account");
  const password = page.getByLabel("Пароль от СДО", { exact: true });
  await password.fill("synthetic-password");
  await page.getByRole("button", { name: "Назад" }).click();
  await page.getByRole("textbox", { name: "Номер группы" }).fill("TEST-02");
  await page.getByRole("button", { name: "Продолжить" }).click();
  await expect(password).toHaveValue("");
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth,
    ),
  ).toBe(true);
  await expect(page.getByRole("button", { name: "Продолжить" })).toBeDisabled();
});
