import { expect, test } from "@playwright/test";

test("foundation opens without auth or external calls", async ({ page }) => {
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(error.message));
  await page.goto("/");
  await expect(
    page.getByRole("heading", { name: "StudGroup 2.0" }),
  ).toBeVisible();
  await expect(
    page.getByText("Интерфейс готов. Авторизация ещё не подключена."),
  ).toBeVisible();
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= window.innerWidth,
    ),
  ).toBe(true);
  expect(errors).toEqual([]);
});

test("unknown route has a working return action", async ({ page }) => {
  await page.goto("/unknown");
  await expect(
    page.getByRole("heading", { name: "Страница не найдена" }),
  ).toBeVisible();
  await page.getByRole("link", { name: "На главную" }).click();
  await expect(page).toHaveURL("/");
});

test("offline and reconnect are visible", async ({ page, context }) => {
  await page.goto("/");
  await context.setOffline(true);
  await expect(
    page.getByText("Нет подключения к сети. Проверьте соединение."),
  ).toBeVisible();
  await context.setOffline(false);
  await expect(
    page.getByText("Нет подключения к сети. Проверьте соединение."),
  ).toHaveCount(0);
});

test("viewport height is constrained to the visible area", async ({ page }) => {
  await page.goto("/");
  const fits = await page.locator(".app-shell").evaluate((shell) => {
    return (
      shell.getBoundingClientRect().height <=
      (window.visualViewport?.height ?? window.innerHeight) + 1
    );
  });
  expect(fits).toBe(true);
});
