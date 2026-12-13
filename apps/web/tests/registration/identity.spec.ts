import { createHmac, randomUUID, randomInt } from "node:crypto";
import { expect, test, type Page } from "@playwright/test";

function proof(user: number, age = 0) {
  const key = process.env.SG_REGISTRATION_TEST_SIGNING_KEY;
  if (!key?.startsWith("synthetic-")) throw new Error("Synthetic key required");
  const fields = new URLSearchParams({
    auth_date: String(Math.floor(Date.now() / 1000) - age),
    query_id: randomUUID(),
    signature: "synthetic",
    user: JSON.stringify({ id: user, first_name: "Synthetic" }),
  });
  const data = [...fields]
    .sort(([a], [b]) => a.localeCompare(b))
    .map(([k, v]) => k + "=" + v)
    .join("\n");
  const secret = createHmac("sha256", "WebAppData").update(key).digest();
  fields.set("hash", createHmac("sha256", secret).update(data).digest("hex"));
  return fields.toString();
}
const id = () => 2 ** 50 + randomInt(1, 2 ** 40);

async function launch(page: Page, raw: string) {
  await page.addInitScript((value) => {
    Object.defineProperty(window, "syntheticLaunch", {
      value,
      configurable: true,
    });
  }, raw);
  const runtimeErrors: string[] = [];
  page.on("pageerror", (error) => runtimeErrors.push(error.name));
  const response = await page.goto("/tests/integration/registration-live.html");
  expect(response?.status()).toBe(200);
  const consent = page.getByRole("button", { name: "Согласен на тест" });
  try {
    await expect(consent).toBeVisible({ timeout: 10_000 });
  } catch {
    // Report only static boot diagnostics, not raw launch proof or credentials.
    const diagnostics = {
      runtimeErrors,
      origin: new URL(page.url()).origin,
      rootChildren: await page.locator("#root").count(),
      hasApp: await page.locator(".reg-screen").count(),
      hasFoundation: await page.locator(".app-shell").count(),
      body: (await page.locator("body").innerText()).slice(0, 100),
    };
    throw new Error(JSON.stringify(diagnostics));
  }
  await page.getByRole("button", { name: "Согласен на тест" }).click();
}

test("real backend: consent, validate, save, restore and logout", async ({
  page,
  context,
}, info) => {
  const user = id();
  const requests: string[] = [];
  page.on("request", (req) => {
    if (new URL(req.url()).pathname.startsWith("/api/"))
      requests.push(req.method() + " " + new URL(req.url()).pathname);
  });
  await launch(page, proof(user));
  const field = page.getByRole("textbox", { name: "Имя" });
  await expect(field).toBeVisible();
  const logo = await page.locator(".reg-logo").elementHandle();
  await page.screenshot({ path: info.outputPath("01-name.png") });
  const cookies = await context.cookies();
  expect(
    cookies.find((c) => c.name === "__Host-sg_registration"),
  ).toMatchObject({ httpOnly: true, secure: true, sameSite: "Lax" });
  await field.fill("A".repeat(81));
  await page.getByRole("button", { name: "Продолжить" }).click();
  await expect(page.getByRole("alert")).toHaveText(
    "Проверьте имя и повторите.",
  );
  await field.fill("Тестовое имя");
  await page.getByRole("button", { name: "Продолжить" }).click();
  await expect(page.getByRole("heading", { name: "Шаг 2" })).toBeVisible();
  await page.screenshot({ path: info.outputPath("02-group.png") });
  expect(
    await logo?.evaluate(
      (node) =>
        node.isConnected && document.querySelector(".reg-logo") === node,
    ),
  ).toBe(true);
  await logo?.dispose();
  expect(requests).toEqual(
    expect.arrayContaining([
      "POST /api/auth/telegram",
      "GET /api/registration/state",
      "PUT /api/registration/profile",
    ]),
  );
  const next = await context.newPage();
  await launch(next, proof(user));
  await expect(next.getByRole("heading", { name: "Шаг 2" })).toBeVisible();
  await next.getByRole("button", { name: "Выйти" }).click();
  await expect(next.getByRole("alert")).toContainText("Вы вышли");
  expect(
    (await context.cookies()).find((c) => c.name === "__Host-sg_registration"),
  ).toBeUndefined();
  expect(await next.evaluate(() => localStorage.length)).toBe(0);
});

test("real backend: account switch refuses stale writes without clearing other cookie", async ({
  page,
  context,
}) => {
  await launch(page, proof(id()));
  await expect(page.getByRole("textbox", { name: "Имя" })).toBeVisible();
  const other = await context.newPage();
  await launch(other, proof(id()));
  await expect(other.getByRole("textbox", { name: "Имя" })).toBeVisible();
  // Returning to the stale tab revalidates the old instance context.
  await page.bringToFront();
  if (await page.getByRole("textbox", { name: "Имя" }).isVisible()) {
    await page.evaluate(() => window.dispatchEvent(new Event("online")));
  }
  await expect(page.getByRole("alert")).toContainText("Сессия недействительна");
  await expect(page.getByRole("textbox")).toHaveCount(0);
  await other.getByRole("textbox", { name: "Имя" }).fill("Новый аккаунт");
  await other.getByRole("button", { name: "Продолжить" }).click();
  await expect(other.getByRole("heading", { name: "Шаг 2" })).toBeVisible();
});

test("real backend: expired launch and absent cookie do not expose profile", async ({
  page,
  context,
}) => {
  await launch(page, proof(id(), 600));
  await expect(page.getByRole("alert")).toContainText(
    "Откройте приложение заново",
  );
  await expect(page.getByRole("textbox")).toHaveCount(0);
  const next = await context.newPage();
  await launch(next, proof(id()));
  await expect(next.getByRole("textbox")).toBeVisible();
  await context.clearCookies();
  await next.getByRole("textbox").fill("Тест");
  await next.getByRole("button", { name: "Продолжить" }).click();
  await expect(next.getByRole("alert")).toContainText("Сессия недействительна");
  await expect(next.getByRole("textbox")).toHaveCount(0);
});

test("real backend: offline save does not confirm and reconnect revalidates", async ({
  page,
  context,
}) => {
  await launch(page, proof(id()));
  const field = page.getByRole("textbox", { name: "Имя" });
  await expect(field).toBeVisible();
  await field.fill("Тест сети");
  await context.setOffline(true);
  await page.getByRole("button", { name: "Продолжить" }).click();
  await expect(page.getByRole("alert")).toContainText("Нет подключения");
  await context.setOffline(false);
  await expect(field).toBeVisible();
  await expect(field).toHaveValue("Тест сети");
  await page.getByRole("button", { name: "Продолжить" }).click();
  await expect(page.getByRole("heading", { name: "Шаг 2" })).toBeVisible();
});

test("real backend: database outage returns 503 without profile", async ({
  page,
}) => {
  const response = page.waitForResponse(
    (res) => new URL(res.url()).pathname === "/api/auth/telegram",
  );
  await launch(page, proof(id()));
  expect((await response).status()).toBe(503);
  await expect(page.getByRole("alert")).toContainText(
    "Сервис временно недоступен",
  );
  await expect(page.getByRole("textbox")).toHaveCount(0);
});

test("real backend: draft survives foreground verification without submission", async ({
  page,
}) => {
  await launch(page, proof(id()));
  const field = page.getByRole("textbox", { name: "Имя" });
  await field.fill("  Черновик  ");
  const revalidated = page.waitForResponse(
    (response) =>
      new URL(response.url()).pathname === "/api/registration/state",
  );
  await page.evaluate(() => window.dispatchEvent(new Event("focus")));
  expect((await revalidated).status()).toBe(200);
  await expect(field).toHaveValue("  Черновик  ");
});

test("real backend: failed logout stays hidden until explicit retry", async ({
  page,
  context,
}) => {
  await launch(page, proof(id()));
  await page.getByRole("textbox", { name: "Имя" }).fill("Тест выхода");
  await page.getByRole("button", { name: "Продолжить" }).click();
  await expect(page.getByRole("heading", { name: "Шаг 2" })).toBeVisible();
  await context.setOffline(true);
  await page.getByRole("button", { name: "Выйти" }).click();
  await expect(page.getByRole("alert")).toContainText("Не удалось выйти");
  await context.setOffline(false);
  await page.evaluate(() => window.dispatchEvent(new Event("focus")));
  await expect(page.getByRole("alert")).toContainText("Не удалось выйти");
  await expect(page.getByRole("heading", { name: "Шаг 2" })).toHaveCount(0);
  await expect(page.getByRole("textbox")).toHaveCount(0);
  await page.getByRole("button", { name: "Повторить" }).click();
  await expect(page.getByRole("alert")).toContainText("Вы вышли");
  expect(
    (await context.cookies()).find((c) => c.name === "__Host-sg_registration"),
  ).toBeUndefined();
});

test("real backend: retry logout cannot revoke a replacement account", async ({
  page,
  context,
}) => {
  await launch(page, proof(id()));
  await page.getByRole("textbox", { name: "Имя" }).fill("Старый профиль");
  await page.getByRole("button", { name: "Продолжить" }).click();
  await expect(page.getByRole("heading", { name: "Шаг 2" })).toBeVisible();
  await context.setOffline(true);
  await page.getByRole("button", { name: "Выйти" }).click();
  await expect(page.getByRole("alert")).toContainText("Не удалось выйти");
  await context.setOffline(false);
  const other = await context.newPage();
  await launch(other, proof(id()));
  await expect(other.getByRole("textbox")).toHaveValue("");
  await page.getByRole("button", { name: "Повторить" }).click();
  await expect(page.getByRole("alert")).toContainText("Сессия недействительна");
  await expect(page.getByRole("textbox")).toHaveCount(0);
  await other.getByRole("textbox").fill("Новый профиль");
  await other.getByRole("button", { name: "Продолжить" }).click();
  await expect(other.getByRole("heading", { name: "Шаг 2" })).toBeVisible();
});

test("production build: no synthetic authorization even with launch parameters", async ({
  page,
}) => {
  const calls: string[] = [];
  page.on("request", (req) => {
    if (new URL(req.url()).pathname.startsWith("/api/"))
      calls.push(req.method());
  });
  const params = new URLSearchParams({
    tgWebAppData: proof(id()),
    tgWebAppThemeParams: JSON.stringify({ bg_color: "#ffffff" }),
    tgWebAppVersion: "8.0",
    tgWebAppPlatform: "android",
  });
  await page.goto("/#" + params.toString());
  await expect(page.getByRole("alert")).toContainText(
    "Регистрация пока недоступна",
  );
  await expect(
    page.getByRole("button", { name: "Согласен на тест" }),
  ).toHaveCount(0);
  await expect(page.getByRole("textbox")).toHaveCount(0);
  expect(calls).toEqual([]);
  expect(await page.evaluate(() => localStorage.length)).toBe(0);
});

test("real backend: group and LK consent/storage through HTTPS, restore and keep product locked", async ({
  page,
  context,
}, info) => {
  const user = id();
  const calls: string[] = [];
  page.on("request", (request) => {
    const path = new URL(request.url()).pathname;
    if (path.startsWith("/api/")) calls.push(request.method() + " " + path);
  });
  await launch(page, proof(user));
  const logo = await page.locator(".reg-logo").elementHandle();
  await page.getByRole("textbox", { name: "Имя" }).fill("Synthetic");
  await page.getByRole("button", { name: "Продолжить" }).click();
  await expect(page.getByRole("heading", { name: "Шаг 2" })).toBeVisible();
  expect(
    await logo?.evaluate(
      (node) =>
        node.isConnected && document.querySelector(".reg-logo") === node,
    ),
  ).toBe(true);
  await expect(page.getByRole("combobox", { name: "Вуз" })).toBeVisible();
  const groupField = page.getByRole("textbox", { name: "Код группы" });
  await groupField.fill("SYNTH-" + randomInt(100000, 999999));
  const storedGroup = await groupField.inputValue();
  const groupResponse = page.waitForResponse(
    (response) =>
      new URL(response.url()).pathname === "/api/registration/academic-group" &&
      response.request().method() === "PUT",
  );
  await page.getByRole("button", { name: "Продолжить" }).click();
  expect((await groupResponse).status()).toBe(200);
  await expect(page.getByRole("heading", { name: "Шаг 3" })).toBeVisible();
  expect(
    await logo?.evaluate(
      (node) =>
        node.isConnected && document.querySelector(".reg-logo") === node,
    ),
  ).toBe(true);
  const login = page.getByLabel("Логин ЛК/СДО");
  const password = page.getByLabel("Пароль ЛК/СДО", { exact: true });
  await login.fill("synthetic-login");
  await password.fill("synthetic-test-password");
  const checks = page.getByRole("checkbox");
  await expect(checks).toHaveCount(2);
  await expect(checks.nth(0)).toHaveAccessibleName(/SYNTHETIC TEST ONLY/);
  await expect(checks.nth(1)).toHaveAccessibleName(/SYNTHETIC TEST ONLY/);
  await checks.nth(0).check();
  await expect(page.getByRole("button", { name: "Продолжить" })).toBeDisabled();
  await checks.nth(1).check();
  await page.screenshot({ path: info.outputPath("03-consent.png") });
  const saveResponse = page.waitForResponse(
    (response) =>
      new URL(response.url()).pathname ===
        "/api/registration/university-account" &&
      response.request().method() === "PUT",
  );
  await page.getByRole("button", { name: "Продолжить" }).click();
  expect((await saveResponse).status()).toBe(200);
  await expect(page.getByRole("heading", { name: "Подготовка приложения" })).toBeVisible();
  await expect(
    page.getByText("Подключение к ЛК", { exact: true }),
  ).toBeVisible();
  await expect(
    page.getByText("Готовность приложения", { exact: true }),
  ).toBeVisible();
  await expect(
    page.getByRole("button", { name: "Открыть приложение" }),
  ).toHaveCount(0);
  expect(
    await logo?.evaluate(
      (node) =>
        node.isConnected && document.querySelector(".reg-logo") === node,
    ),
  ).toBe(true);
  await page.screenshot({ path: info.outputPath("04-server-blocked.png") });
  expect(calls).toEqual(
    expect.arrayContaining([
      "GET /api/registration/institutions",
      "PUT /api/registration/academic-group",
      "GET /api/registration/university-account",
      "GET /api/registration/university-account/consent",
      "PUT /api/registration/university-account",
    ]),
  );
  const storageAudit=await page.evaluate(()=>{
    const keys=Object.keys(sessionStorage).sort();
    return {local:localStorage.length,keys,launchCache:keys.filter(key=>{
      const value=sessionStorage.getItem(key)??"";
      return /tgWebAppData|auth_date|auth%5Fdate/i.test(value);
    })};
  });
  console.log("SG_STORAGE_AUDIT",JSON.stringify(storageAudit));
  expect(storageAudit.local).toBe(0);
  expect(storageAudit.keys).toEqual([]);
  const reopened = await context.newPage();
  await launch(reopened, proof(user));
  await expect(reopened.getByRole("heading", { name: "Подготовка приложения" })).toBeVisible();
  expect(storedGroup).toMatch(/^SYNTH-/);
  await expect(
    reopened.getByLabel("Пароль ЛК/СДО", { exact: true }),
  ).toHaveCount(0);
  await expect(
    reopened.getByRole("button", { name: "Открыть приложение" }),
  ).toHaveCount(0);
  // This account is still pending trusted synthetic source results. No admission.
  await expect(reopened.getByRole("button", { name: "Открыть приложение" })).toHaveCount(0);
  await logo?.dispose();
});
