import { expect, test } from "@playwright/test";

test("direct browser launch fails closed without test UI", async ({ page }) => {
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(error.message));
  await page.goto("/");
  await expect(
    page.getByRole("heading", { name: "Ошибка. Перезапустите приложение." }),
  ).toBeVisible();
  await expect(page.getByRole("status")).toHaveCount(0);
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= window.innerWidth,
    ),
  ).toBe(true);
  expect(errors).toEqual([]);
});

test("unknown paths and reconnect cannot start a session without Telegram", async ({
  page,
  context,
}) => {
  const calls: string[] = [];
  page.on("request", (r) => {
    if (new URL(r.url()).pathname.startsWith("/api/")) calls.push(r.url());
  });
  await page.goto("/unknown");
  await expect(page.getByRole("alert")).toHaveText(
    "Ошибка. Перезапустите приложение.",
  );
  await context.setOffline(true);
  await context.setOffline(false);
  await expect(page.getByRole("button")).toHaveCount(0);
  expect(calls).toEqual([]);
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
