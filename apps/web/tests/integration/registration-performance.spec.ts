import { expect, test } from "@playwright/test";
import { randomUUID } from "node:crypto";
import { resolve } from "node:path";
import { build } from "vite";

test.use({ isMobile: true, hasTouch: true, deviceScaleFactor: 3 });

for (const width of [320, 360, 390]) {
  test(
    "Registration UI: preparation frame timing " + width,
    async ({ page, context }) => {
      await page.setViewportSize({ width, height: 780 });
      const cdp = await context.newCDPSession(page);
      await cdp.send("Emulation.setCPUThrottlingRate", { rate: 4 });
      await page.goto("/tests/integration/completion.html?state=preparing");
      const canvas = page.locator("canvas");
      await expect(canvas).toHaveAttribute("data-percent", /\d+/);
      const stats = await page.evaluate(async () => {
        const proto = CanvasRenderingContext2D.prototype;
        const original = proto.clearRect;
        let draws = 0;
        proto.clearRect = function (...args) {
          if (this.canvas.isConnected) draws++;
          original.apply(this, args);
        };
        const times: number[] = [];
        const frame = () =>
          new Promise<number>((done) => requestAnimationFrame(done));
        const start = await frame();
        do {
          times.push(await frame());
        } while (times.at(-1)! - start < 4100);
        const gaps = times
          .slice(1)
          .map((t, i) => t - times[i]!)
          .sort((a, b) => a - b);
        const elapsed = times.at(-1)! - start;
        Object.defineProperty(document, "hidden", {
          configurable: true,
          value: true,
        });
        document.dispatchEvent(new Event("visibilitychange"));
        const before = draws;
        await frame();
        await frame();
        delete (document as { hidden?: boolean }).hidden;
        document.dispatchEvent(new Event("visibilitychange"));
        proto.clearRect = original;
        return {
          draws,
          hiddenDraws: draws - before,
          fps: Math.round((1000 * times.length) / elapsed),
          p95FrameMs: Math.round(gaps[Math.floor(gaps.length * 0.95)]!),
          maxGapMs: Math.round(gaps.at(-1)!),
        };
      });
      process.stdout.write(
        "SG sphere " + width + " CPU4 " + JSON.stringify(stats) + "\n",
      );
      expect(stats.hiddenDraws).toBe(0);
      expect(stats.draws).toBeGreaterThan(35);
      expect(stats.fps).toBeGreaterThanOrEqual(20);
      expect(stats.p95FrameMs).toBeLessThanOrEqual(80);
    },
  );
}

test("Registration UI: confirmed step and chooser timings", async ({
  page,
}) => {
  const result = await build({
    configFile: false,
    mode: "production",
    logLevel: "silent",
    esbuild: { jsx: "automatic" },
    define: { "process.env.NODE_ENV": JSON.stringify("production") },
    build: {
      write: false,
      cssCodeSplit: false,
      lib: {
        entry: resolve("tests/integration/registration-performance.tsx"),
        formats: ["iife"],
        name: "RegistrationTest",
      },
    },
  });
  const chunks = (Array.isArray(result) ? result : [result]).flatMap(
    (bundle) => ("output" in bundle ? bundle.output : []),
  );
  const js = chunks.find((x) => x.type === "chunk");
  const css = chunks.find(
    (x) => x.type === "asset" && x.fileName.endsWith(".css"),
  );
  if (!js || !css || css.type !== "asset") throw new Error("Missing assets");
  const group_id = randomUUID();
  const expires = new Date(Date.now() + 120000).toISOString();
  const state = {
    registration_session_id: randomUUID(),
    user_id: randomUUID(),
    display_name: "Test",
    academic_group: {
      id: group_id,
      group_code: "DEMO",
      institution_id: "ranepa",
    },
    registration_complete: false,
    access_scope: "registration",
    session_expires_at: expires,
  };
  const connection = {
    group_id,
    mode: "install",
    status: "awaiting_bot",
    action: "await_bot",
    candidate: null,
    attempt_expires_at: expires,
    verified_at: null,
    registration_complete: false,
    access_scope: "registration",
  };
  await page.route("**/probe", (r) =>
    r.fulfill({
      contentType: "text/html",
      body: '<meta name="viewport" content="width=device-width, initial-scale=1"><div id="root"></div>',
    }),
  );
  await page.setViewportSize({ width: 360, height: 780 });
  for (const slow of [false, true]) {
    let saved = false,
      puts = 0,
      issues = 0,
      operation = "";
    await page.route("**/api/**", async (r) => {
      const req = r.request(),
        path = new URL(req.url()).pathname;
      if (path.endsWith("/institutions"))
        return r.fulfill({
          json: { institutions: [{ id: "ranepa", name: "РАНХиГС" }] },
        });
      if (path.endsWith("/consent"))
        return r.fulfill({
          json: {
            documents: [
              "university_account_storage",
              "university_account_access",
            ].map((purpose) => ({
              purpose,
              version: "v1",
              text: "test",
              synthetic: false,
              document_sha256: "a".repeat(64),
            })),
          },
        });
      if (path.endsWith("/university-account")) {
        if (req.method() === "PUT") {
          puts++;
          operation = req.postDataJSON().operation_id;
          await new Promise((done) => setTimeout(done, slow ? 550 : 120));
          saved = true;
          if (slow) return r.abort("failed");
        } else if (saved)
          expect(req.headers()["x-operation-id"]).toBe(operation);
        const consent = saved ? "accepted" : "required";
        return r.fulfill({
          json: {
            revision: saved ? 1 : 0,
            credentials_status: saved ? "saved" : "not_saved",
            verification_status: "not_verified",
            storage_consent_status: consent,
            access_consent_status: consent,
          },
        });
      }
      if (path.endsWith("/attempt")) {
        issues++;
        await new Promise((done) => setTimeout(done, slow ? 1100 : 10));
        return r.fulfill({
          json: {
            connection,
            expires_at: expires,
            launch_url:
              "https://t.me/StudyBot?startgroup=" +
              "x".repeat(43) +
              "&admin=manage_chat",
          },
        });
      }
      if (path.endsWith("/telegram-connection"))
        return r.fulfill({ json: connection });
      return r.fulfill({
        json: {
          ...state,
          next_step: saved ? "bot_connection" : "university_account",
        },
      });
    });
    await page.goto("/probe");
    await page.addStyleTag({ content: String(css.source) });
    // The client captures its transport at construction.
    await page.evaluate(() => {
      const stamp = (key: string) => {
        if (!performance.getEntriesByName(key).length) performance.mark(key);
      };
      const fetch = window.fetch;
      window.fetch = async (input, init) => {
        if (!performance.getEntriesByName("submit").length)
          return fetch(input, init);
        const key =
          init?.method === "PUT"
            ? "put"
            : String(input).endsWith("/attempt")
              ? "issue"
              : "read";
        stamp(key);
        try {
          return await fetch(input, init);
        } finally {
          stamp(key + "End");
        }
      };
    });
    await page.addScriptTag({ content: js.code });
    await expect(page.locator(".reg-screen")).toHaveAttribute(
      "data-intro-phase",
      "ready",
    );
    await page.getByLabel("Логин ЛК/СДО", { exact: true }).fill("synthetic");
    await page.getByLabel("Пароль ЛК/СДО", { exact: true }).fill("synthetic");
    for (const check of await page.getByRole("checkbox").all())
      await check.check();
    await page.evaluate(() => {
      const logo = document.querySelector(".reg-logo");
      const seen = new Set<string>();
      const stamp = (key: string) => {
        if (!seen.has(key)) {
          seen.add(key);
          performance.mark(key);
        }
      };
      document.addEventListener(
        "click",
        (e) => {
          const el = (e.target as Element).closest("button");
          if (el)
            stamp(
              el.matches(".reg-back")
                ? "back"
                : el.matches(".completion-telegram")
                  ? "tap"
                  : "submit",
            );
        },
        true,
      );
      new MutationObserver(() => {
        if (logo !== document.querySelector(".reg-logo")) stamp("replaced");
        const action = document.querySelector(".completion-telegram");
        if (document.querySelector(".reg-primary[aria-busy=true]")) {
          const key = action ? "chooserFeedback" : "feedback";
          stamp(key);
          requestAnimationFrame(() => stamp(key + "Frame"));
        }
        if (
          !action &&
          seen.has("back") &&
          document.querySelector(".reg-step-motion[data-direction=back] input")
        ) {
          stamp("backRender");
          requestAnimationFrame(() => stamp("backFrame"));
        }
        if (action) {
          stamp("render");
          requestAnimationFrame(() => stamp("frame"));
        }
      }).observe(document.body, {
        childList: true,
        attributes: true,
        subtree: true,
      });
    });
    await page.getByRole("button", { name: "Продолжить" }).click();
    const telegram = page.getByRole("button", { name: "Открыть Telegram" });
    await expect(telegram).toBeVisible();
    if (!slow)
      await page.waitForFunction(
        () => performance.getEntriesByName("issueEnd").length > 0,
      );
    await telegram.click();
    await page.waitForFunction(
      () => performance.getEntriesByName("opened").length > 0,
    );
    await page.getByRole("button", { name: "Назад" }).click();
    await expect(page.getByLabel("Логин ЛК/СДО", { exact: true })).toHaveValue(
      "synthetic",
    );
    await page.waitForFunction(
      () => performance.getEntriesByName("backFrame").length > 0,
    );
    const m: Record<string, number> = await page.evaluate(() =>
      Object.fromEntries(
        performance.getEntriesByType("mark").map((e) => [e.name, e.startTime]),
      ),
    );
    const diff = (a: string, b: string) => Math.round(m[b]! - m[a]!);
    const stats = {
      slow,
      feedback: diff("submit", "feedbackFrame"),
      apiStart: diff("submit", "put"),
      put: diff("put", "putEnd"),
      read: diff("read", "readEnd"),
      render: diff("submit", "render"),
      frame: diff("submit", "frame"),
      issue: diff("issue", "issueEnd"),
      busy: slow ? diff("tap", "chooserFeedbackFrame") : null,
      open: diff("tap", "opened"),
      backRender: diff("back", "backRender"),
      backFrame: diff("back", "backFrame"),
    };
    process.stdout.write("SG transition ms " + JSON.stringify(stats) + "\n");
    expect(m.replaced).toBeUndefined();
    expect(stats.feedback).toBeLessThanOrEqual(200);
    expect(stats.backFrame).toBeLessThanOrEqual(200);
    expect(m.render!).toBeGreaterThanOrEqual(m.putEnd!);
    expect(stats.open).toBeLessThan(slow ? 2000 : 1000);
    if (slow) expect(stats.busy).toBeLessThanOrEqual(200);
    expect([puts, issues]).toEqual([1, 1]);
    await page.unroute("**/api/**");
  }
});
