import { expect, test } from "@playwright/test";
import { writeFile } from "node:fs/promises";

const fixture = "/tests/integration/registration.html";

test.use({ video: "on" });

test("Registration UI: V3 intro is one continuous logo with transparent silhouette", async ({
  page,
}, info) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.addInitScript(() => {
    const phases: string[] = [];
    let firstLogo: Element | null = null;
    let stable = true;
    let blocked = true;
    const observer = new MutationObserver(() => {
      const frame = document.querySelector(".reg-screen");
      const phase = frame?.getAttribute("data-intro-phase");
      const logo = frame?.querySelector(".reg-logo");
      if (logo && !firstLogo) firstLogo = logo;
      if (logo && logo !== firstLogo) stable = false;
      if (phase && phases.at(-1) !== phase) {
        phases.push(phase);
        if (
          phase !== "ready" &&
          !frame?.querySelector("main")?.hasAttribute("inert")
        )
          blocked = false;
      }
    });
    observer.observe(document, {
      childList: true,
      subtree: true,
      attributes: true,
      attributeFilter: ["data-intro-phase"],
    });
    Object.defineProperty(window, "sgIntroProbe", {
      value: () => ({ phases, stable, blocked }),
    });
  });
  await page.goto(fixture);
  const frame = page.locator(".reg-screen");
  // Capture natural playback in video. A screenshot can take longer than a
  // short phase, so assertions use the independent mutation history.
  await expect(frame.locator(".reg-symbol")).toHaveJSProperty("complete", true);
  if ((await frame.getAttribute("data-intro-phase")) === "icon") {
    await page.screenshot({ path: info.outputPath("v3-01-icon.png") });
  }
  const halo = await frame.locator(".reg-symbol-halo").evaluate((el) => ({
    source:
      (el as HTMLImageElement).src ===
      (el.nextElementSibling as HTMLImageElement).src,
    filter: getComputedStyle(el).filter,
    background: getComputedStyle(el).backgroundColor,
  }));
  expect(halo.source).toBe(true);
  expect(halo.filter).toContain("blur");
  expect(halo.background).toBe("rgba(0, 0, 0, 0)");
  if ((await frame.getAttribute("data-intro-phase")) === "word") {
    await page.screenshot({ path: info.outputPath("v3-02-reveal.png") });
  }
  await expect(frame).toHaveAttribute("data-intro-phase", "ready");
  await expect(frame.locator("main")).not.toHaveAttribute("inert", "");
  await expect(page.getByRole("textbox", { name: "Имя" })).toBeVisible();
  await expect
    .poll(() =>
      frame
        .locator(".reg-logo")
        .evaluate((el) => Math.round(el.getBoundingClientRect().width)),
    )
    .toBe(160);
  await page.waitForTimeout(430);
  await page.screenshot({ path: info.outputPath("v3-04-name.png") });
  const result = await page.evaluate(() =>
    (
      window as unknown as {
        sgIntroProbe: () => {
          phases: string[];
          stable: boolean;
          blocked: boolean;
        };
      }
    ).sgIntroProbe(),
  );
  expect(result.phases).toEqual([
    "initial",
    "icon",
    "word",
    "hold",
    "dock",
    "ready",
  ]);
  expect(result.stable).toBe(true);
  expect(result.blocked).toBe(true);
  await expect(page.getByRole("img", { name: "StudGroup" })).toHaveCount(1);
});

test("Registration UI: reduced motion and keyboard resize interrupt intro", async ({
  page,
}) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto(fixture);
  await expect(page.locator(".reg-screen")).toHaveAttribute(
    "data-intro-phase",
    "icon",
  );
  await page.emulateMedia({ reducedMotion: "reduce" });
  await expect(page.locator(".reg-screen")).toHaveAttribute(
    "data-intro-phase",
    "ready",
  );
  await expect(page.getByRole("textbox", { name: "Имя" })).toBeEditable();
  await page.emulateMedia({ reducedMotion: "no-preference" });
  await page.reload();
  await expect(page.locator(".reg-screen")).toHaveAttribute(
    "data-intro-phase",
    "icon",
  );
  await page.setViewportSize({ width: 320, height: 420 });
  await expect(page.locator(".reg-screen")).toHaveAttribute(
    "data-intro-phase",
    "ready",
  );
  await page.getByRole("textbox", { name: "Имя" }).fill("Тест");
  await expect(page.getByRole("button", { name: "Продолжить" })).toBeEnabled();
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth,
    ),
  ).toBe(true);
});

test("Registration UI: no replay after view replacement and safe directional transitions", async ({
  page,
}) => {
  await page.goto(fixture + "?restored&account-test");
  const field = page.getByRole("textbox", { name: "Имя" });
  await expect(field).toHaveValue("Тест");
  await field.fill("Старое значение");
  await page.getByRole("button", { name: "Сменить тестовый аккаунт" }).click();
  await expect(page.locator(".reg-screen")).toHaveAttribute(
    "data-intro-phase",
    "ready",
  );
  await expect(field).toHaveValue("");
  await page.goto(fixture + "?motion-test");
  await page
    .getByRole("textbox", { name: "Тестовое поле" })
    .fill("Старое значение");
  await page.getByRole("button", { name: "Выход" }).click();
  const outgoing = page.locator('.reg-step-motion[data-motion="exit"]');
  await expect(outgoing).toHaveAttribute("inert", "");
  await page.getByRole("button", { name: "Вперёд" }).click();
  await expect(outgoing).toHaveCount(0);
  await expect(
    page.getByRole("heading", { name: "Проверка перехода 0" }),
  ).toHaveCount(0);
  await expect(
    page.getByRole("textbox", { name: "Тестовое поле" }),
  ).toHaveValue("");
  await expect(
    page.locator(
      '.reg-step-motion[data-direction="forward"][data-motion="enter"]',
    ),
  ).toHaveCount(1);
  await page.getByRole("button", { name: "Назад" }).click();
  await expect(
    page.locator(
      '.reg-step-motion[data-direction="back"][data-motion="enter"]',
    ),
  ).toHaveCount(1);
});

test("Registration UI: V3 intro mobile frame cadence", async ({
  browser,
}, info) => {
  const context = await browser.newContext({
    viewport: { width: 390, height: 844 },
    deviceScaleFactor: 3,
    isMobile: true,
    hasTouch: true,
  });
  const page = await context.newPage();
  try {
    await page.addInitScript(() => {
      const times: number[] = [];
      Object.assign(window, { introTimes: times });
      const measure = (now: number) => {
        const phase = document
          .querySelector(".reg-screen")
          ?.getAttribute("data-intro-phase");
        if (phase && phase !== "ready") times.push(now);
        if (!phase || phase !== "ready") requestAnimationFrame(measure);
      };
      requestAnimationFrame(measure);
    });
    const cdp = await context.newCDPSession(page);
    await cdp.send("Emulation.setCPUThrottlingRate", { rate: 2 });
    await page.goto(fixture);
    await expect(page.locator(".reg-screen")).toHaveAttribute(
      "data-intro-phase",
      "ready",
    );
    const stats = await page.evaluate(() => {
      const times = (window as unknown as { introTimes: number[] }).introTimes;
      const intervals = times
        .slice(1)
        .map((time, i) => time - (times[i] ?? time))
        .sort((a, b) => a - b);
      return {
        samples: intervals.length,
        fps:
          (intervals.length * 1000) /
          Math.max(1, (times.at(-1) ?? 0) - (times[0] ?? 0)),
        p95FrameMs:
          intervals[Math.max(0, Math.ceil(intervals.length * 0.95) - 1)] ?? 0,
      };
    });
    process.stdout.write(
      "V3 intro mobile metrics: " + JSON.stringify(stats) + "\n",
    );
    await writeFile(
      info.outputPath("intro-performance.json"),
      JSON.stringify(stats, null, 2),
    );
    expect(stats.samples).toBeGreaterThanOrEqual(20);
    expect(stats.fps).toBeGreaterThanOrEqual(20);
    expect(stats.p95FrameMs).toBeLessThanOrEqual(80);
  } finally {
    await context.close();
  }
});
