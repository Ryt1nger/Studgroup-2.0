import { expect, test } from "@playwright/test";

const fixture = "/tests/integration/registration.html";

test.use({ video: "on" });

test("Registration UI: name, clear, validation, and confirmed view", async ({
  page,
}) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto(fixture);
  await expect(page.locator(".reg-screen")).toHaveAttribute(
    "data-intro-phase",
    "ready",
  );
  await expect(page.getByRole("heading", { name: "Шаг 1" })).toBeVisible();
  const input = page.getByRole("textbox", { name: "Имя" });
  await expect(page.getByRole("button", { name: "Продолжить" })).toBeDisabled();
  await expect(page.getByRole("button", { name: "Очистить имя" })).toHaveCount(
    0,
  );
  await input.fill("Тест");
  await page.getByRole("button", { name: "Очистить имя" }).click();
  await expect(input).toHaveValue("");
  await expect(input).toBeFocused();
  await input.fill("Тест");
  await page.getByRole("button", { name: "Продолжить" }).click();
  await expect(page.getByRole("button", { name: "Продолжить" })).toBeDisabled();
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
  await page.evaluate(async () => {
    await new Promise(requestAnimationFrame);
    await new Promise(requestAnimationFrame);
  });
  const stable = await sample();
  await page.waitForTimeout(180);
  expect(await sample()).toBe(stable);
  await page.screenshot({ path: testInfo.outputPath("living-matter.png") });
  await page.getByRole("button", { name: "Назад" }).click();
  await expect(canvas).toHaveCount(0);
});

test("Registration UI: clears stale account view", async ({ page }) => {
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

test("Registration UI: Living Matter mobile rendering budget", async ({
  browser,
}, testInfo) => {
  const context = await browser.newContext({
    viewport: { width: 390, height: 844 },
    deviceScaleFactor: 3,
    isMobile: true,
    hasTouch: true,
  });
  const page = await context.newPage();
  try {
    await page.addInitScript(() => {
      const samples: number[] = [];
      const times: number[] = [];
      Object.assign(window, { matterSamples: samples, matterTimes: times });
      const raf = window.requestAnimationFrame.bind(window);
      const clear = CanvasRenderingContext2D.prototype.clearRect;
      let drew = false;
      CanvasRenderingContext2D.prototype.clearRect = function (x, y, w, h) {
        if (this.canvas.closest(".reg-screen")) drew = true;
        return clear.call(this, x, y, w, h);
      };
      window.requestAnimationFrame = (callback) =>
        raf((timestamp) => {
          drew = false;
          const start = performance.now();
          callback(timestamp);
          if (drew) {
            samples.push(performance.now() - start);
            times.push(timestamp);
          }
        });
    });
    const cdp = await context.newCDPSession(page);
    await cdp.send("Emulation.setCPUThrottlingRate", { rate: 2 });
    await page.goto(fixture + "?matter");
    await expect(page.locator("canvas")).toBeVisible();
    await page.waitForTimeout(3000);
    const stats = await page.evaluate(() => {
      const measured = window as unknown as Window & {
        matterSamples: number[];
        matterTimes: number[];
      };
      const sorted = [...measured.matterSamples].sort((a, b) => a - b);
      const start = measured.matterTimes[0] ?? 0;
      const end = measured.matterTimes.at(-1) ?? 0;
      const canvas = document.querySelector("canvas");
      if (!canvas) throw new Error("Canvas missing");
      return {
        frames: sorted.length,
        fps: ((sorted.length - 1) * 1000) / Math.max(1, end - start),
        p95Ms: sorted[Math.max(0, Math.ceil(sorted.length * 0.95) - 1)] ?? 0,
        cssWidth: canvas.clientWidth,
        bitmapWidth: canvas.width,
      };
    });
    const fs = await import("node:fs/promises");
    await fs.writeFile(
      testInfo.outputPath("living-matter-performance.json"),
      JSON.stringify(stats, null, 2),
    );
    process.stdout.write(
      "Living Matter mobile metrics: " + JSON.stringify(stats) + "\n",
    );
    expect(stats.frames).toBeGreaterThanOrEqual(35);
    expect(stats.fps).toBeGreaterThanOrEqual(15);
    expect(stats.p95Ms).toBeLessThanOrEqual(65);
    expect(stats.bitmapWidth).toBeLessThanOrEqual(stats.cssWidth * 2 + 1);
    await page.screenshot({
      path: testInfo.outputPath("living-matter-mobile.png"),
    });
  } finally {
    await context.close();
  }
});

test("Registration UI: readiness gates the intro and step transitions", async ({
  page,
}) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto(fixture + "?readiness-test");
  const screen = page.locator(".reg-screen");
  const logo = page.locator(".reg-logo");
  await expect(screen).toHaveAttribute("data-intro-phase", "hold");
  await page.waitForTimeout(1100);
  await expect(screen).toHaveAttribute("data-intro-phase", "hold");
  const geometry = await screen.evaluate((node) => {
    const frame = node.getBoundingClientRect();
    const mark = node.querySelector(".reg-logo")!.getBoundingClientRect();
    return {
      x: Math.abs(mark.left + mark.width / 2 - frame.left - frame.width / 2),
      y: Math.abs(mark.top + mark.height / 2 - frame.top - frame.height / 2),
    };
  });
  expect(geometry.x).toBeLessThan(3);
  expect(geometry.y).toBeLessThan(3);
  const identity = await logo.elementHandle();
  await page.getByRole("button", { name: "Данные готовы" }).click();
  await expect(screen).toHaveAttribute("data-intro-phase", "dock");
  await expect(screen).toHaveAttribute("data-intro-phase", "ready");
  const first = page.getByRole("heading", { name: "Готовый шаг 1" });
  await expect(first).toBeVisible();
  await page.getByRole("button", { name: "Следующий шаг" }).click();
  await expect(first).toBeVisible();
  await expect(
    page.getByRole("heading", { name: "Готовый шаг 2" }),
  ).toBeVisible();
  await expect(screen).toHaveAttribute("data-intro-phase", "ready");
  await expect(page.locator("canvas")).toHaveCount(0);
  expect(
    await identity?.evaluate(
      (node) =>
        node.isConnected && document.querySelector(".reg-logo") === node,
    ),
  ).toBe(true);
  await identity?.dispose();
});

test("Registration UI: stale Telegram height cannot compress the form", async ({
  page,
}) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.goto(fixture);
  await page.evaluate(() => {
    document.documentElement.style.setProperty("--tg-viewport-height", "480px");
  });
  const screen = page.locator(".reg-screen");
  await expect(screen).toHaveAttribute("data-intro-phase", "ready");
  const layout = await screen.evaluate((node) => {
    const frame = node.getBoundingClientRect();
    const body = node.querySelector(".reg-body")!.getBoundingClientRect();
    const content = node.querySelector(".reg-content")!.getBoundingClientRect();
    const footer = node.querySelector(".reg-footer")!.getBoundingClientRect();
    return {
      height: frame.height,
      centered: Math.abs(
        content.top + content.height / 2 - body.top - body.height / 2,
      ),
      footerBottom: frame.bottom - footer.bottom,
    };
  });
  expect(layout.height).toBeGreaterThan(830);
  expect(layout.centered).toBeLessThan(4);
  expect(layout.footerBottom).toBeLessThan(90);
});

test("Registration UI: action controls have no pointer highlight or press scaling", async ({
  page,
}) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto(fixture);
  await expect(page.locator(".reg-screen")).toHaveAttribute(
    "data-intro-phase",
    "ready",
  );
  await page.getByRole("textbox", { name: "Имя" }).fill("Тест");
  const button = page.getByRole("button", { name: "Продолжить" });
  await expect(button).toBeEnabled();
  const readStyle = () =>
    button.evaluate((node) => {
      const css = getComputedStyle(node);
      return {
        highlight: css.getPropertyValue("-webkit-tap-highlight-color"),
        selection: css.userSelect,
        transform: css.transform,
        background: css.backgroundColor,
        color: css.color,
        opacity: css.opacity,
      };
    });
  const before = await readStyle();
  expect(before.highlight).toBe("rgba(0, 0, 0, 0)");
  expect(before.selection).toBe("none");
  const rect = (await button.boundingBox())!;
  await page.mouse.move(rect.x + rect.width / 2, rect.y + rect.height / 2);
  await page.mouse.down();
  expect(await readStyle()).toEqual(before);
  await page.mouse.move(0, 0);
  await page.mouse.up();
});
