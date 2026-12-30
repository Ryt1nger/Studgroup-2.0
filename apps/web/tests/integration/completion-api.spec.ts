import { expect, test, type Page } from "@playwright/test";
import type { ConnectionState } from "../../src/features/registration/completion/api";

test.use({
  viewport: { width: 390, height: 844 },
  video: "on",
});

test.beforeEach(async ({ page }) => {
  await page.emulateMedia({ reducedMotion: "reduce" });
});

const route = "/tests/integration/completion-api.html";
const prefix = "/api/registration/telegram-connection";
const groupId = "00000000-0000-4000-8000-000000000001";
const sessionId = "00000000-0000-4000-8000-000000000002";
const candidateId = "00000000-0000-4000-8000-000000000003";
const expiry = "2026-12-13T23:59:00Z";
const fresh: ConnectionState = {
  group_id: groupId,
  mode: "install",
  status: "not_started",
  action: "install",
  candidate: null,
  attempt_expires_at: null,
  verified_at: null,
  registration_complete: false,
  access_scope: "registration",
};
const awaiting: ConnectionState = {
  ...fresh,
  status: "awaiting_bot",
  action: "await_bot",
  attempt_expires_at: expiry,
};
const selected: ConnectionState = {
  ...awaiting,
  status: "candidate_ready",
  action: "confirm",
  candidate: { candidate_id: candidateId, label: "Учебная группа" },
};
const membership: ConnectionState = {
  ...fresh,
  mode: "verify",
  action: "verify",
};
const verified: ConnectionState = {
  ...membership,
  status: "verified",
  action: "none",
  verified_at: expiry,
};

type Reply = { status?: number; json: unknown };
type Handler = (method: string, path: string, body: unknown) => Reply;

async function mockApi(page: Page, handle: Handler) {
  await page.route("**/api/registration/telegram-connection**", async (r) => {
    const req = r.request();
    expect(req.headers()["x-registration-session-id"]).toBe(sessionId);
    const method = req.method();
    const path = new URL(req.url()).pathname.slice(prefix.length);
    const body = req.postData() ? req.postDataJSON() : undefined;
    const result = handle(method, path, body);
    await r.fulfill({
      status: result.status ?? 200,
      json: result.json,
      headers: { "Cache-Control": "no-store" },
    });
  });
}

function error(code: string, status = 409): Reply {
  return {
    status,
    json: { error: { code, message: "", request_id: "synthetic" } },
  };
}

async function resume(page: Page) {
  await page.evaluate(() => window.dispatchEvent(new Event("pageshow")));
}

test("Registration UI completion install", async ({ page }, info) => {
  let state = fresh;
  let issues = 0;
  let confirms = 0;
  let cancels = 0;
  await mockApi(page, (method, path, body) => {
    if (method === "POST" && path === "/attempt") {
      expect(body).toEqual({});
      issues++;
      state = awaiting;
      return {
        json: { connection: state, launch_url: null, expires_at: expiry },
      };
    }
    if (method === "DELETE" && path === "/attempt") {
      cancels++;
      state = fresh;
    }
    if (method === "POST" && path === "/confirm") {
      confirms++;
      expect(body).toEqual({ candidate_id: candidateId });
      state = verified;
    }
    return { json: state };
  });
  await page.goto(route);
  await page.getByRole("button", { name: "Начать подключение" }).click();
  await expect(page.getByText("Подключите бота к чату группы")).toBeVisible();
  expect(issues).toBe(1);
  state = selected;
  await resume(page);
  await expect(page.getByText("Учебная группа")).toBeVisible();
  await page.screenshot({ path: info.outputPath("01-candidate.png") });
  await page.getByRole("button", { name: "Отменить выбор" }).click();
  const install = page.getByRole("button", { name: "Начать подключение" });
  await expect(install).toBeVisible();
  expect(cancels).toBe(1);
  await page.getByRole("button", { name: "Начать подключение" }).click();
  await expect(page.getByText("Подключите бота к чату группы")).toBeVisible();
  state = selected;
  await page.getByRole("button", { name: "Проверить статус" }).click();
  await page.getByRole("button", { name: "Подтвердить чат" }).click();
  await expect(page.getByText("Бот добавлен")).toBeVisible();
  expect(confirms).toBe(1);
  await expect(page.getByText("Всё готово")).toHaveCount(0);
  await page.screenshot({ path: info.outputPath("02-connected.png") });
});

test("Registration UI completion membership", async ({ page }, info) => {
  let state: ConnectionState = {
    ...membership,
    status: "pending",
    action: "wait_for_installer",
  };
  let verification = 0;
  await mockApi(page, (method, path) => {
    expect(path).not.toBe("/attempt");
    if (method === "POST" && path === "/verify") {
      verification++;
      if (verification === 1)
        return error("telegram_membership_not_confirmed", 403);
      state = verified;
    }
    return { json: state };
  });
  await page.goto(route);
  await expect(page.getByText("Подключение уже начато")).toBeVisible();
  await page.screenshot({ path: info.outputPath("03-waiting.png") });
  state = membership;
  await page.getByRole("button", { name: "Проверить статус" }).click();
  await page.getByRole("button", { name: "Проверить членство" }).click();
  await expect(page.getByRole("alert")).toContainText("членство");
  // Unknown / failed snapshots are first re-read.
  await page.getByRole("button", { name: "Повторить проверку" }).click();
  await page.getByRole("button", { name: "Проверить членство" }).click();
  await expect(page.getByText("Членство подтверждено")).toBeVisible();
  expect(verification).toBe(2);
  await expect(page.getByText("Всё готово")).toHaveCount(0);
});

test("Registration UI completion recovery", async ({ page }, info) => {
  let state = selected;
  let confirms = 0;
  let verifies = 0;
  await mockApi(page, (method, path) => {
    if (method === "POST" && path === "/confirm") {
      confirms++;
      state = { ...fresh, status: "pending", action: "recover" };
      return error("dependency_unavailable", 503);
    }
    if (method === "POST" && path === "/verify") {
      verifies++;
      state = verified;
    }
    expect(path).not.toBe("/attempt");
    return { json: state };
  });
  await page.goto(route);
  await page.getByRole("button", { name: "Подтвердить чат" }).click();
  const unknown = page.getByText("Не удалось уточнить результат", {
    exact: false,
  });
  await expect(unknown).toBeVisible();
  await expect(page.getByText("Бот добавлен")).toHaveCount(0);
  await page.screenshot({ path: info.outputPath("04-uncertain.png") });
  await page.getByRole("button", { name: "Проверить статус" }).click();
  const recovery = page.getByText("Дождитесь проверки результата", {
    exact: false,
  });
  await expect(recovery).toBeVisible();
  await page.getByRole("button", { name: "Проверить статус" }).click();
  await expect(page.getByText("Членство подтверждено")).toBeVisible();
  expect(confirms).toBe(1);
  expect(verifies).toBe(1);
});

test("Registration UI completion expiry", async ({ page }, info) => {
  let state: ConnectionState = { ...fresh, status: "expired" };
  let issues = 0;
  await mockApi(page, (method, path) => {
    if (method === "POST" && path === "/attempt") {
      issues++;
      state = awaiting;
      return {
        json: { connection: state, launch_url: null, expires_at: expiry },
      };
    }
    if (method === "POST" && path === "/verify") {
      state = verified;
    }
    return { json: state };
  });
  await page.goto(route);
  await expect(page.getByText("Время подключения истекло")).toBeVisible();
  await page.getByRole("button", { name: "Начать заново" }).click();
  await expect(page.getByText("Подключите бота к чату группы")).toBeVisible();
  state = { ...membership, status: "connection_lost" };
  await resume(page);
  const alert = page.getByRole("alert");
  await expect(alert).toContainText("ранее подключённом чате");
  const install = page.getByRole("button", { name: "Начать подключение" });
  await expect(install).toHaveCount(0);
  await page.screenshot({ path: info.outputPath("05-lost.png") });
  await page.getByRole("button", { name: "Повторить проверку" }).click();
  await expect(page.getByText("Членство подтверждено")).toBeVisible();
  expect(issues).toBe(1);
  state = { ...membership, status: "observation_stale" };
  await resume(page);
  await expect(page.getByRole("alert")).toContainText("устарело");
  const restart = page.getByRole("button", { name: "Начать заново" });
  await expect(restart).toHaveCount(0);
});

test("Registration UI completion preparation", async ({ page }, info) => {
  const job = {
    status: "running",
    stage: "collecting",
    attempts: 1,
    error_code: null,
  };
  const done = { ...job, status: "succeeded", stage: "done" };
  let prepared = false;
  let admitted = false;
  let completeCalls = 0;
  await page.route("**/api/registration/preparation", async (r) => {
    expect(r.request().method()).toBe("GET");
    await r.fulfill({
      json: {
        shared: done,
        personal: prepared ? done : job,
        registration_complete: admitted,
        access_scope: admitted ? "product" : "registration",
        can_complete: prepared,
        blockers: prepared ? [] : ["personal_data_pending"],
      },
    });
  });
  await page.route("**/api/registration/complete", async (r) => {
    expect(r.request().method()).toBe("POST");
    expect(r.request().postDataJSON()).toEqual({});
    completeCalls++;
    admitted = true;
    await r.fulfill({
      json: {
        registration_session_id: sessionId,
        user_id: "00000000-0000-4000-8000-000000000004",
        academic_group: { id: groupId },
        registration_complete: true,
        access_scope: "product",
        next_step: "completed",
      },
    });
  });
  await page.goto(route + "?preparation");
  const progress = page.getByRole("progressbar");
  await expect(progress).toHaveAttribute("aria-valuenow", "55");
  const canvas = progress.locator("canvas");
  await expect(canvas).toHaveAttribute("data-percent", "55");
  // A restored 2D context is blank even if width and percent did not change.
  const beforeLoss = await canvas.evaluate((el: HTMLCanvasElement) => {
    const saved = el.toDataURL();
    el.getContext("2d")!.reset();
    return saved;
  });
  expect(
    await canvas.evaluate((el: HTMLCanvasElement) => el.toDataURL()),
  ).not.toBe(beforeLoss);
  await canvas.dispatchEvent("contextrestored");
  await expect
    .poll(() => canvas.evaluate((el: HTMLCanvasElement) => el.toDataURL()))
    .toBe(beforeLoss);
  await expect(page.locator(".completion-task-done")).toHaveCount(2);
  await expect(page.locator(".completion-task-running")).toHaveCount(1);
  await expect(page.locator(".completion-task-pending")).toHaveCount(1);
  await expect(page.getByText("Подключение к сервисам")).toBeVisible();
  await expect(page.getByText("Загрузка расписания")).toBeVisible();
  await expect(page.getByText("Синхронизация данных")).toBeVisible();
  await expect(page.getByText("Подготовка главного экрана")).toBeVisible();
  const enter = page.getByRole("button", { name: "Войти в приложение" });
  await expect(enter).toHaveCount(0);
  const back = page.getByRole("button", { name: "Назад", exact: true });
  await expect(back).toBeEnabled();
  await expect(back).toHaveClass("reg-primary");
  await expect(page.locator(".reg-back")).toHaveCount(0);
  await expect(page.getByText("Всё готово")).toHaveCount(0);
  const glide = page.locator(".completion-task-running .task-glide");
  await expect(glide).toHaveCSS("animation-name", "none");
  await expect(page.locator(".completion-task-running svg")).toHaveCount(0);
  await expect(page.locator(".completion-task-done").first()).toHaveCSS(
    "background-color",
    "rgb(19, 133, 87)",
  );
  await page.emulateMedia({ reducedMotion: "no-preference" });
  await expect(glide).toHaveCSS("animation-name", "task-sweep");
  await expect(glide).toHaveCSS("animation-timing-function", "ease-in-out");
  await expect(glide).toHaveCSS("animation-duration", "0.9s");
  await expect(glide).toHaveCSS("animation-direction", "alternate");
  await expect(glide).toHaveCSS("animation-iteration-count", "infinite");
  await page.emulateMedia({ reducedMotion: "reduce" });
  for (const [width, height] of [
    [320, 568],
    [360, 677],
    [360, 690],
    [400, 644],
    [390, 844],
  ] as const) {
    await page.setViewportSize({ width, height });
    // WebView/Chromium applies resize and canvas ResizeObserver work on a
    // rendering frame. Measure the settled layout, not mixed viewport frames.
    await page.evaluate(async () => {
      await document.fonts.ready;
      await new Promise<void>((resolve) => {
        requestAnimationFrame(() => requestAnimationFrame(() => resolve()));
      });
    });
    const layout = await page.evaluate(() => {
      const title = document.querySelector(".completion-cloud h1")!;
      const range = document.createRange();
      range.selectNodeContents(title);
      const cloud = title.parentElement!.getBoundingClientRect();
      const list = document
        .querySelector(".completion-tasks")!
        .getBoundingClientRect();
      return {
        ratio: range.getBoundingClientRect().width / cloud.width,
        offset: Math.abs(list.left + list.width / 2 - innerWidth / 2),
        inset: list.left,
        bottom: list.bottom,
        footerTop: document
          .querySelector(".reg-footer .reg-primary")!
          .getBoundingClientRect().top,
        viewport: [innerWidth, innerHeight],
      };
    });
    expect(layout.ratio).toBeLessThan(0.61);
    expect(layout.offset).toBeLessThan(1);
    expect(layout.inset).toBeGreaterThan(width * 0.1);
    expect(layout.viewport).toEqual([width, height]);
    expect(layout.bottom).toBeLessThan(layout.footerTop);
    await page.screenshot({
      path: info.outputPath(`preparation-${width}-${height}.png`),
    });
  }
  await page.screenshot({ path: info.outputPath("06-preparation.png") });
  await back.click();
  await expect(page.getByRole("heading", { name: "Шаг 4" })).toBeVisible();
  expect(completeCalls).toBe(0);
  prepared = true;
  await page.reload();
  await expect(progress).toHaveAttribute("aria-valuenow", "100");
  await expect(enter).toBeEnabled();
  expect(completeCalls).toBe(0);
  await enter.click();
  await expect(
    page.getByText("Регистрация завершена. Добро пожаловать в StudGroup."),
  ).toBeVisible();
  expect(completeCalls).toBe(1);
  await page.screenshot({ path: info.outputPath("07-admitted.png") });
});
