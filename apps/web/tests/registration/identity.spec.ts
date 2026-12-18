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
    await expect(page.locator("canvas")).toHaveCount(0);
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
  await page.evaluate(() =>
    document.dispatchEvent(new Event("visibilitychange")),
  );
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
      calls.push(req.method() + " " + new URL(req.url()).pathname);
  });
  const params = new URLSearchParams({
    tgWebAppData: proof(id()),
    tgWebAppThemeParams: JSON.stringify({ bg_color: "#ffffff" }),
    tgWebAppVersion: "8.0",
    tgWebAppPlatform: "android",
  });
  await page.goto("/#" + params.toString());
  await expect(page.getByRole("alert")).toContainText(
    "Ошибка. Перезапустите приложение.",
  );
  await expect(
    page.getByRole("button", { name: "Согласен на тест" }),
  ).toHaveCount(0);
  await expect(page.getByRole("textbox")).toHaveCount(0);
  expect(calls).toEqual(["POST /api/auth/telegram"]);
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
  await expect(checks.nth(0)).toHaveAccessibleName(/хранение и обработку/);
  await expect(checks.nth(1)).toHaveAccessibleName(/доступ к личному кабинету/);
  for (const detail of await page
    .locator(".academic-consent-row details")
    .all()) {
    await detail.locator("summary").click();
    await expect(detail.locator("p")).toContainText("SYNTHETIC TEST ONLY");
    await detail.locator("summary").click();
  }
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
  await expect(
    page.getByRole("heading", { name: "Подготовка приложения" }),
  ).toBeVisible();
  await expect(page.getByText("Подключение к сервисам")).toBeVisible();
  await expect(page.getByText("Загрузка расписания")).toBeVisible();
  await expect(page.getByText("Синхронизация данных")).toBeVisible();
  await expect(page.getByText("Подготовка главного экрана")).toBeVisible();
  await expect(
    page.getByRole("button", { name: "Перейти в приложение" }),
  ).toBeDisabled();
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
  const storageAudit = await page.evaluate(() => {
    const keys = Object.keys(sessionStorage).sort();
    return {
      local: localStorage.length,
      keys,
      launchCache: keys.filter((key) => {
        const value = sessionStorage.getItem(key) ?? "";
        return /tgWebAppData|auth_date|auth%5Fdate|synthetic-login|synthetic-test-password/i.test(
          value,
        );
      }),
    };
  });
  expect(storageAudit.local).toBe(0);
  expect(storageAudit.launchCache).toEqual([]);
  // The locked Telegram SDK writes presentation-only theme/viewport state.
  // Never permit arbitrary keys or the signed launch-parameter cache.
  expect(
    storageAudit.keys.filter(
      (key) => key !== "tapps/themeParams" && key !== "tapps/viewport",
    ),
  ).toEqual([]);
  const reopened = await context.newPage();
  await launch(reopened, proof(user));
  await expect(
    reopened.getByRole("heading", { name: "Подготовка приложения" }),
  ).toBeVisible();
  expect(storedGroup).toMatch(/^SYNTH-/);
  await expect(
    reopened.getByLabel("Пароль ЛК/СДО", { exact: true }),
  ).toHaveCount(0);
  await expect(
    reopened.getByRole("button", { name: "Перейти в приложение" }),
  ).toBeDisabled();
  // This account is still pending trusted synthetic source results. No admission.
  await expect(
    reopened.getByRole("button", { name: "Перейти в приложение" }),
  ).toBeDisabled();
  await logo?.dispose();
});

test("native final: first and later student complete through real gateway and reenter", async ({
  page,
  browser,
}, info) => {
  test.setTimeout(150000);
  const first = Number(process.env.SG_NATIVE_FIRST);
  const later = Number(process.env.SG_NATIVE_LATER);
  const groupCode = process.env.SG_NATIVE_GROUP;
  if (
    !Number.isSafeInteger(first) ||
    !Number.isSafeInteger(later) ||
    !groupCode?.startsWith("E2E-")
  )
    throw Error("Native synthetic fixture required");
  const callsA: string[] = [];
  const callsB: string[] = [];
  const captureCalls = (page: Page, calls: string[]) =>
    page.on("request", (request) => {
      const url = new URL(request.url());
      if (url.pathname.startsWith("/api/"))
        calls.push(request.method() + " " + url.pathname);
    });
  const button = (page: Page, name: string) =>
    page.getByRole("button", { name, exact: true });
  async function fill(page: Page, uid: number, name: string) {
    await launch(page, proof(uid));
    const logo = await page.locator(".reg-logo").elementHandle();
    await page.getByRole("textbox", { name: "Имя" }).fill(name);
    await button(page, "Продолжить").click();
    await page.getByRole("textbox", { name: "Код группы" }).fill(groupCode!);
    await button(page, "Продолжить").click();
    await page
      .getByLabel("Логин ЛК/СДО", { exact: true })
      .fill("synthetic-e2e-login");
    await page
      .getByLabel("Пароль ЛК/СДО", { exact: true })
      .fill("synthetic-e2e-password");
    const checks = page.getByRole("checkbox");
    await checks.nth(0).check();
    await expect(button(page, "Продолжить")).toBeDisabled();
    await checks.nth(1).check();
    await button(page, "Продолжить").click();
    return async () => {
      expect(
        await logo?.evaluate(
          (node) =>
            node.isConnected && document.querySelector(".reg-logo") === node,
        ),
      ).toBe(true);
      await expect(page.locator(".reg-screen")).toHaveCount(1);
    };
  }
  captureCalls(page, callsA);
  const sameA = await fill(page, first, "Первый тестовый студент");
  await expect(button(page, "Начать подключение")).toBeVisible({
    timeout: 30000,
  });
  await sameA();
  await page.screenshot({ path: info.outputPath("first-install.png") });
  // Separate browser context prevents accidental cross-tab cookie replacement.
  const second = await browser.newContext({
    baseURL: "https://studgroup.test:8443",
    ignoreHTTPSErrors: true,
    viewport: { width: 390, height: 844 },
    recordVideo: { dir: info.outputPath("later-video") },
  });
  try {
    const other = await second.newPage();
    captureCalls(other, callsB);
    const sameB = await fill(other, later, "Следующий тестовый студент");
    await expect(
      other.getByText("Дождитесь подключения бота", { exact: false }),
    ).toBeVisible({ timeout: 30000 });
    await sameB();
    await other.screenshot({ path: info.outputPath("later-wait.png") });
    // Real issue/observe/confirm. Internal fixture emits an authentic synthetic
    // StartEvent through the existing boundary, not a fake HTTP response.
    await button(page, "Начать подключение").click();
    await expect(button(page, "Подтвердить чат")).toBeVisible({
      timeout: 30000,
    });
    await expect(
      page.getByText("Учебная группа • TEST", { exact: true }),
    ).toBeVisible();
    await page.screenshot({ path: info.outputPath("first-confirm.png") });
    await button(page, "Подтвердить чат").click();
    await expect(page.getByText("Бот добавлен", { exact: true })).toBeVisible();
    await sameA();
    await button(page, "Продолжить").click();
    await expect(button(page, "Перейти в приложение")).toBeVisible({
      timeout: 30000,
    });
    await page.screenshot({ path: info.outputPath("first-preparation.png") });
    await expect(button(page, "Открыть приложение")).toHaveCount(0);
    const completion = page.waitForResponse(
      (response) =>
        new URL(response.url()).pathname === "/api/registration/complete" &&
        response.request().method() === "POST",
    );
    await button(page, "Перейти в приложение").click();
    const response = await completion;
    expect(response.status()).toBe(200);
    expect(await response.json()).toMatchObject({
      registration_complete: true,
      access_scope: "product",
      next_step: "completed",
    });
    await expect(page.getByRole("heading", { name: "Главная" })).toBeVisible();
    await sameA();
    await page.screenshot({ path: info.outputPath("first-home.png") });
    // Existing group: no second bot install; verify current membership.
    await expect(button(other, "Проверить членство")).toBeVisible({
      timeout: 30000,
    });
    await expect(button(other, "Начать подключение")).toHaveCount(0);
    await button(other, "Проверить членство").click();
    await expect(
      other.getByText("Членство подтверждено", { exact: true }),
    ).toBeVisible();
    await button(other, "Продолжить").click();
    await expect(button(other, "Перейти в приложение")).toBeVisible({
      timeout: 30000,
    });
    await other.screenshot({ path: info.outputPath("later-preparation.png") });
    const secondComplete = other.waitForResponse(
      (response) =>
        new URL(response.url()).pathname === "/api/registration/complete" &&
        response.request().method() === "POST",
    );
    await button(other, "Перейти в приложение").click();
    const secondResponse = await secondComplete;
    expect(secondResponse.status()).toBe(200);
    expect(await secondResponse.json()).toMatchObject({
      registration_complete: true,
      access_scope: "product",
      next_step: "completed",
    });
    await expect(other.getByRole("heading", { name: "Главная" })).toBeVisible();
    await sameB();
    expect(
      callsA.filter(
        (call) => call === "POST /api/registration/telegram-connection/attempt",
      ),
    ).toHaveLength(1);
    expect(callsB).not.toContain(
      "POST /api/registration/telegram-connection/attempt",
    );
    expect(callsB).toContain(
      "POST /api/registration/telegram-connection/verify",
    );
    // Fresh signed proof after logout returns directly to admitted home.
    await button(page, "Выйти").click();
    await expect(page.getByRole("alert")).toContainText("Вы вышли");
    await launch(page, proof(first));
    await expect(page.getByRole("heading", { name: "Главная" })).toBeVisible();
    await expect(page.getByRole("textbox")).toHaveCount(0);
    await page.screenshot({ path: info.outputPath("first-reentry.png") });
    await button(other, "Выйти").click();
    await launch(other, proof(later));
    await expect(other.getByRole("heading", { name: "Главная" })).toBeVisible();
    await expect(other.getByRole("textbox")).toHaveCount(0);
    await other.screenshot({ path: info.outputPath("later-reentry.png") });
  } finally {
    await second.close();
  }
});
