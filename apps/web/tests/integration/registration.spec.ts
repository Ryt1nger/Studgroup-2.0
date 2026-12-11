import { expect, test } from "@playwright/test";

const fixture = "/tests/integration/registration.html";

test.use({ video: "on" });

test("Registration UI: name, clear, validation, and confirmed view", async ({
  page,
}) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto(fixture);
  await expect(page.getByRole("heading", { name: "Шаг 1" })).toBeVisible();
  const input = page.getByRole("textbox", { name: "Имя" });
  await page.getByRole("button", { name: "Продолжить" }).click();
  await expect(page.getByRole("alert")).toHaveText("Введите имя");
  await input.fill("Тест");
  await page.getByRole("button", { name: "Очистить имя" }).click();
  await expect(input).toHaveValue("");
  await expect(input).toBeFocused();
  await input.fill("Тест");
  await page.getByRole("button", { name: "Продолжить" }).click();
  await expect(
    page.getByRole("button", { name: "Сохранение…" }),
  ).toBeDisabled();
  await expect(page.getByRole("status")).toHaveText("Сохранено");
});

test("Registration UI: restored view, error and short viewport", async ({
  page,
}) => {
  await page.setViewportSize({ width: 320, height: 420 });
  await page.goto(fixture + "?restored&error");
  const input = page.getByRole("textbox", { name: "Имя" });
  await expect(input).toHaveValue("Тест");
  await input.focus();
  await page.getByRole("button", { name: "Продолжить" }).click();
  await expect(page.getByRole("alert")).toHaveText("Не удалось сохранить имя");
  await expect(input).toHaveValue("Тест");
  await expect(page.getByRole("button", { name: "Продолжить" })).toBeEnabled();
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth,
    ),
  ).toBe(true);
});

test("Registration UI: screenshot of name screen", async ({
  page,
}, testInfo) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.goto(fixture);
  await expect(page.getByRole("heading", { name: "Шаг 1" })).toBeVisible();
  await page.screenshot({ path: testInfo.outputPath("01-name.png") });
});

test("Registration UI: Living Matter moves and reduced motion freezes", async ({
  page,
}, testInfo) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto(fixture + "?matter");
  const canvas = page.locator("canvas");
  await expect(canvas).toBeVisible();
  const sample = () =>
    canvas.evaluate((element: HTMLCanvasElement) => {
      const ctx = element.getContext("2d");
      if (!ctx) throw new Error("Missing Canvas context");
      const data = ctx.getImageData(0, 0, element.width, element.height).data;
      let hash = 2166136261;
      for (const byte of data) hash = Math.imul(hash ^ byte, 16777619);
      return hash >>> 0;
    });
  const first = await sample();
  await expect.poll(sample).not.toBe(first);
  await page.emulateMedia({ reducedMotion: "reduce" });
  // Media query change events are delivered asynchronously by the browser.
  await page.evaluate(
    () => new Promise<void>((resolve) => {
      requestAnimationFrame(() => requestAnimationFrame(() => resolve()));
    }),
  );
  const stable = await sample();
  await page.waitForTimeout(180);
  expect(await sample()).toBe(stable);
  await page.screenshot({ path: testInfo.outputPath("living-matter.png") });
  await page.getByRole("button", { name: "Назад" }).click();
  await expect(canvas).toHaveCount(0);
});

test("Registration UI: previous account state is removed on context change and auth error", async ({
  page,
}) => {
  await page.goto(fixture + "?restored&account-test");
  const input = page.getByRole("textbox", { name: "Имя" });
  await expect(input).toHaveValue("Тест");
  await input.fill("Старый черновик");
  await page.getByRole("button", { name: "Сменить тестовый аккаунт" }).click();
  await expect(input).toHaveValue("");
  await input.fill("Другой черновик");
  await page.getByRole("button", { name: "Ошибка входа" }).click();
  await expect(input).toHaveCount(0);
  await expect(page.getByRole("alert")).toHaveText("Не удалось войти");
  await page.getByRole("button", { name: "Повторить" }).click();
  await expect(input).toHaveValue("");
  expect(await page.evaluate(() => localStorage.length)).toBe(0);
});
