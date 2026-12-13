import { expect, test, type Page } from "@playwright/test";
import { pathToFileURL } from "node:url";
import {
  assertSingleFrame,
  trackLogo,
  assertVisibleLayout,
} from "./visual-audit";

const html = process.env.SG_VISUAL_HTML;
if (!html) throw new Error("Missing autonomous preview path");
const url = pathToFileURL(html).href;
const step = (page: Page) => page.locator(".review-stage");
const action = (page: Page, name: string) =>
  step(page).getByRole("button", { name, exact: true });
const next = (page: Page) => action(page, "Продолжить");
const fault = (page: Page, value: string) =>
  page.getByLabel("Ошибка при следующем действии").selectOption(value);
const capture = async (page: Page, path: string) => {
  await page.waitForTimeout(430);
  await page.locator(".reg-screen").screenshot({ path });
};

async function open(page: Page) {
  const unexpected: string[] = [];
  page.on("request", (request) => {
    if (request.url() !== url && !request.url().startsWith("data:"))
      unexpected.push(request.url());
  });
  await page.goto(url);
  await expect(page.locator(".reg-screen")).toHaveAttribute(
    "data-intro-phase",
    "ready",
  );
  await assertSingleFrame(page);
  return () => expect(unexpected).toEqual([]);
}

async function identity(page: Page) {
  await page.getByRole("textbox", { name: "Имя" }).fill("Демо");
  await next(page).click();
  await page.getByRole("textbox", { name: "Номер группы" }).fill("DEMO-01");
  await next(page).click();
}
async function account(page: Page) {
  await page.getByLabel("Логин от СДО").fill("demo-login");
  await page.getByLabel("Пароль от СДО", { exact: true }).fill("demo-password");
  const checks = step(page).getByRole("checkbox");
  await checks.nth(0).check();
  await expect(next(page)).toBeDisabled();
  await checks.nth(1).check();
  await next(page).click();
}
async function finish(page: Page) {
  await next(page).click();
  await page.getByRole("button", { name: "Демо: завершить задачи" }).click();
  await expect(step(page).getByText("Всё готово", { exact: true })).toHaveCount(
    0,
  );
  await page
    .getByRole("button", { name: "Демо: подтвердить готовность" })
    .click();
  await expect(
    step(page).getByText("Всё готово", { exact: true }),
  ).toBeVisible();
}

test("first participant, explicit confirmation and final check", async ({
  page,
}, info) => {
  const network = await open(page);
  const logo = await trackLogo(page);
  await capture(page, info.outputPath("01-name.png"));
  await page.getByRole("textbox", { name: "Имя" }).fill("Демо");
  await next(page).click();
  await logo.assertUnchanged();
  await page.getByRole("textbox", { name: "Номер группы" }).fill("DEMO-01");
  await capture(page, info.outputPath("02-group.png"));
  await next(page).click();
  await logo.assertUnchanged();
  await page.getByLabel("Логин от СДО").fill("demo-login");
  await page.getByLabel("Пароль от СДО", { exact: true }).fill("demo-password");
  await step(page).getByRole("checkbox").nth(0).check();
  await step(page).getByRole("checkbox").nth(1).check();
  await capture(page, info.outputPath("03-account.png"));
  await next(page).click();
  await logo.assertUnchanged();
  await capture(page, info.outputPath("04-install.png"));
  await action(page, "Открыть Telegram").click();
  await action(page, "Я уже добавил(а) бота →").click();
  await logo.assertUnchanged();
  await capture(page, info.outputPath("05-checking.png"));
  await page.getByRole("button", { name: "Демо: результат проверки" }).click();
  await expect(
    step(page).getByText("Учебная группа • ДЕМО", { exact: true }),
  ).toBeVisible();
  await logo.assertUnchanged();
  await capture(page, info.outputPath("06-confirm-chat.png"));
  await action(page, "Подтвердить чат").click();
  await logo.assertUnchanged();
  await capture(page, info.outputPath("07-connected.png"));
  await next(page).click();
  await logo.assertUnchanged();
  await capture(page, info.outputPath("08-preparing.png"));
  await page.getByRole("button", { name: "Демо: завершить задачи" }).click();
  await expect(step(page).getByText("Всё готово", { exact: true })).toHaveCount(
    0,
  );
  await page
    .getByRole("button", { name: "Демо: подтвердить готовность" })
    .click();
  await logo.assertUnchanged();
  await capture(page, info.outputPath("09-ready.png"));
  await action(page, "Открыть приложение").click();
  await expect(
    page.getByText(
      "Демонстрация завершена. Рабочее приложение не открывается.",
    ),
  ).toBeVisible();
  await expect(page.locator(".reg-step-motion .reg-enter")).toHaveCount(0);
  network();
  await logo.dispose();
});

test("later participant and waiting state", async ({ page }, info) => {
  const network = await open(page);
  const logo = await trackLogo(page);
  await page.getByLabel("Сценарий").selectOption("waiting");
  await identity(page);
  await account(page);
  await capture(page, info.outputPath("04-waiting.png"));
  await fault(page, "waiting");
  await action(page, "Проверить статус").click();
  await expect(step(page).getByRole("alert")).toBeVisible();
  await action(page, "Проверить статус").click();
  await logo.assertUnchanged();
  await capture(page, info.outputPath("04-membership.png"));
  await expect(action(page, "Открыть Telegram")).toHaveCount(0);
  await action(page, "Проверить членство").click();
  await fault(page, "check");
  await page.getByRole("button", { name: "Демо: результат проверки" }).click();
  await expect(step(page).getByRole("alert")).toBeVisible();
  await action(page, "Повторить проверку").click();
  await page.getByRole("button", { name: "Демо: результат проверки" }).click();
  await expect(
    step(page).getByText("Членство подтверждено", { exact: true }),
  ).toBeVisible();
  await logo.assertUnchanged();
  await finish(page);
  await logo.assertUnchanged();
  await capture(page, info.outputPath("09-later-ready.png"));
  network();
  await logo.dispose();
});

test("errors, cancel, expiry, retry and nonsecret draft retention", async ({
  page,
}) => {
  const network = await open(page);
  const logo = await trackLogo(page);
  await page.getByRole("textbox", { name: "Имя" }).fill("Демо");
  await fault(page, "name");
  await next(page).click();
  await expect(step(page).getByRole("alert")).toBeVisible();
  await next(page).click();
  await page.getByRole("textbox", { name: "Номер группы" }).fill("DEMO-01");
  await fault(page, "group");
  await next(page).click();
  await expect(step(page).getByRole("alert")).toBeVisible();
  await action(page, "← Назад").click();
  await expect(page.getByRole("textbox", { name: "Имя" })).toHaveValue("Демо");
  await next(page).click();
  await expect(page.getByRole("textbox", { name: "Номер группы" })).toHaveValue(
    "DEMO-01",
  );
  await next(page).click();
  await page.getByLabel("Логин от СДО").fill("demo-login");
  await page.getByLabel("Пароль от СДО", { exact: true }).fill("demo-password");
  await action(page, "← Назад").click();
  await next(page).click();
  await expect(page.getByLabel("Логин от СДО")).toHaveValue("demo-login");
  await expect(page.getByLabel("Пароль от СДО", { exact: true })).toHaveValue(
    "",
  );
  await fault(page, "account");
  await account(page);
  await expect(step(page).getByRole("alert")).toBeVisible();
  await expect(page.getByLabel("Пароль от СДО", { exact: true })).toHaveValue(
    "",
  );
  await expect(page.getByLabel("Логин от СДО")).toHaveValue("demo-login");
  await page.getByLabel("Пароль от СДО", { exact: true }).fill("demo-password");
  await action(page, "Повторить").click();
  await fault(page, "open");
  await action(page, "Открыть Telegram").click();
  await expect(step(page).getByRole("alert")).toBeVisible();
  await action(page, "Открыть Telegram").click();
  await action(page, "Я уже добавил(а) бота →").click();
  await fault(page, "expired");
  await page.getByRole("button", { name: "Демо: результат проверки" }).click();
  await action(page, "Начать заново").click();
  await action(page, "Я уже добавил(а) бота →").click();
  await page.getByRole("button", { name: "Демо: результат проверки" }).click();
  await action(page, "Отменить выбор").click();
  await action(page, "Я уже добавил(а) бота →").click();
  await page.getByRole("button", { name: "Демо: результат проверки" }).click();
  await fault(page, "confirm");
  await action(page, "Подтвердить чат").click();
  await expect(step(page).getByRole("alert")).toBeVisible();
  await action(page, "Подтвердить чат").click();
  await next(page).click();
  await fault(page, "prepare");
  await page.getByRole("button", { name: "Демо: завершить задачи" }).click();
  await action(page, "Повторить подготовку").click();
  await page.getByRole("button", { name: "Демо: завершить задачи" }).click();
  await page
    .getByRole("button", { name: "Демо: подтвердить готовность" })
    .click();
  await logo.assertUnchanged();
  await expect(page.locator(".reg-screen")).toHaveAttribute(
    "data-intro-phase",
    "ready",
  );
  network();
  await logo.dispose();
});

test("small viewport, safe area and reduced motion", async ({ page }, info) => {
  await page.setViewportSize({ width: 320, height: 420 });
  await page.emulateMedia({ reducedMotion: "reduce" });
  const network = await open(page);
  const logo = await trackLogo(page);
  await page.getByLabel("Safe area").check();
  await identity(page);
  const field = page.getByLabel("Пароль от СДО", { exact: true });
  await field.fill("demo-password");
  await field.focus();
  await assertVisibleLayout(page, next(page), field);
  // A keyboard-like viewport shrink must keep the active input reachable.
  await page.setViewportSize({ width: 390, height: 844 });
  await field.focus();
  await page.setViewportSize({ width: 390, height: 420 });
  await assertVisibleLayout(page, next(page), field);
  await capture(page, info.outputPath("compact-safe-account.png"));
  await logo.assertUnchanged();
  await expect(page.locator(".reg-screen")).toHaveAttribute(
    "data-intro-phase",
    "ready",
  );
  network();
  await logo.dispose();
});
