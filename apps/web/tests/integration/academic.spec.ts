import { expect, test, type Page } from "@playwright/test";

const fixture = "/tests/integration/academic.html";

async function credentials(page: Page) {
  await page.getByLabel("Логин ЛК/СДО").fill("synthetic-login");
  await page.getByLabel("Пароль ЛК/СДО").fill("synthetic-password");
}

async function consent(page: Page) {
  const checks = page.getByRole("checkbox");
  await checks.nth(0).check();
  await checks.nth(1).check();
}

test.use({ video: "on" });

test("Registration UI: final academic flow", async ({ page }, testInfo) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.goto(fixture);
  await page.getByRole("textbox", { name: "Имя" }).fill("Synthetic");
  await page.getByRole("button", { name: "Продолжить" }).click();
  await expect(page.getByRole("heading", { name: "Шаг 2" })).toBeVisible();
  const group = page.getByRole("textbox", { name: "Код группы" });
  await expect(page.getByRole("combobox", { name: "Вуз" })).toHaveValue(
    "ranepa",
  );
  await expect(page.getByRole("button", { name: "Продолжить" })).toBeDisabled();
  await group.fill("invalid");
  await page.getByRole("button", { name: "Продолжить" }).click();
  await expect(page.getByRole("alert")).toContainText("официальный код");
  await group.fill(" demo-01.2 ");
  await page.screenshot({ path: testInfo.outputPath("02-academic-group.png") });
  await page.getByRole("button", { name: "Продолжить" }).click();
  await expect(page.getByRole("heading", { name: "Шаг 3" })).toBeVisible();
  await page.screenshot({
    path: testInfo.outputPath("03-university-account.png"),
  });
  await credentials(page);
  const next = page.getByRole("button", { name: "Продолжить" });
  const password = page.getByLabel("Пароль ЛК/СДО");
  await page.getByRole("button", { name: "Показать пароль" }).click();
  await expect(password).toHaveAttribute("type", "text");
  await page.getByRole("button", { name: "Скрыть пароль" }).click();
  await expect(password).toHaveAttribute("type", "password");
  const checks = page.getByRole("checkbox");
  await expect(checks).toHaveCount(2);
  await checks.nth(0).check();
  await expect(checks.nth(1)).not.toBeChecked();
  await expect(next).toBeDisabled();
  await checks.nth(0).uncheck();
  await checks.nth(1).check();
  await expect(checks.nth(0)).not.toBeChecked();
  await expect(next).toBeDisabled();
  await checks.nth(0).check();
  await next.click();
  await expect(page.getByText(/Реквизиты сохранены/)).toHaveCount(0);
  await expect(password).toHaveValue("");
  await expect(password).toHaveAttribute("type", "password");
  await expect(checks.nth(0)).toBeChecked();
  await expect(checks.nth(1)).toBeChecked();
  await next.click();
  await expect(page.getByRole("status")).toHaveText(
    "Следующий шаг: подключение бота (тест)",
  );
});

test("Registration UI: uncertain LK save recovery", async ({ page }) => {
  await page.goto(fixture + "?account&lost");
  await credentials(page);
  await consent(page);
  await page.getByRole("button", { name: "Продолжить" }).click();
  await expect(page.getByRole("alert")).toContainText("Результат сохранения");
  await expect(page.getByLabel("Пароль ЛК/СДО")).toHaveCount(0);
  await page.getByRole("button", { name: "Восстановить состояние" }).click();
  await expect(page.getByLabel("Пароль ЛК/СДО", { exact: true })).toHaveValue(
    "",
  );
  await expect(page.getByRole("button", { name: "Продолжить" })).toBeEnabled();
  expect(
    await page.evaluate(() => [localStorage.length, sessionStorage.length]),
  ).toEqual([0, 0]);
});

test("Registration UI: context change clears credentials and consent", async ({
  page,
}) => {
  await page.goto(fixture + "?account");
  await credentials(page);
  await consent(page);
  await page.evaluate(() => {
    window.dispatchEvent(new Event("synthetic-context-switch"));
  });
  await expect(page.getByLabel("Логин ЛК/СДО")).toHaveValue("");
  await expect(page.getByLabel("Пароль ЛК/СДО")).toHaveValue("");
  await expect(page.getByRole("checkbox").nth(0)).not.toBeChecked();
  await expect(page.getByRole("checkbox").nth(1)).not.toBeChecked();
  await expect(page.getByRole("button", { name: "Продолжить" })).toBeDisabled();
});

test("Registration UI: saved group and explicit removal", async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 420 });
  await page.goto(fixture + "?account");
  await page.getByRole("button", { name: "Назад" }).click();
  const group = page.getByRole("textbox", { name: "Код группы" });
  await expect(group).toHaveValue("DEMO-01.2");
  await expect(group).toHaveAttribute("readonly", "");
  await page.getByRole("button", { name: "Продолжить" }).click();
  await credentials(page);
  await consent(page);
  await page.getByRole("button", { name: "Продолжить" }).click();
  await expect(page.getByLabel("Пароль ЛК/СДО", { exact: true })).toHaveValue(
    "",
  );
  await expect(page.getByRole("button", { name: "Продолжить" })).toBeEnabled();
  await page.getByText("Управление согласиями").click();
  await page.getByRole("button", { name: "Удалить реквизиты" }).click();
  await page.getByRole("button", { name: "Подтвердить удаление" }).click();
  await expect(page.getByText("Управление согласиями")).toHaveCount(0);
  await expect(page.getByRole("checkbox").nth(0)).not.toBeChecked();
  await expect(page.getByRole("checkbox").nth(1)).not.toBeChecked();
  await expect(page.getByRole("button", { name: "Продолжить" })).toBeDisabled();
  await expect(page.getByLabel("Пароль ЛК/СДО")).toHaveValue("");
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth,
    ),
  ).toBe(true);
});
