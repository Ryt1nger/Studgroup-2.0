import { expect, test } from "@playwright/test";
import { pathToFileURL } from "node:url";

const html = process.env.SG_VISUAL_HTML;
if (!html) throw new Error("Missing autonomous preview path");
test.use({ hasTouch: true, isMobile: true });

for (const width of [320, 360, 390]) {
  test(`Android-style keyboard overlay keeps fields visible at ${width}px`, async ({
    page,
  }) => {
    await page.setViewportSize({ width, height: 780 });
    await page.emulateMedia({ reducedMotion: "reduce" });
    await page.goto(pathToFileURL(html).href);
    // Remove review-only controls; the product frame fills the window as in Telegram.
    await page.addStyleTag({
      content:
        ".review-tools{display:none!important}.visual-review{padding:0!important;gap:0!important}.review-stage{width:100%!important;height:100%!important}",
    });
    const screen = page.locator(".reg-screen");
    await expect(screen).toHaveAttribute("data-intro-phase", "ready");
    const logo = await page.locator(".reg-logo").boundingBox();
    const setHostHeight = async (height: number) => {
      await page.evaluate(
        (height) =>
          document.documentElement.style.setProperty(
            "--tg-viewport-height",
            `${height}px`,
          ),
        height,
      );
    };
    const check = async (
      field: ReturnType<typeof page.getByLabel>,
      height: number,
    ) => {
      await field.focus();
      await expect(screen).toHaveAttribute("data-keyboard-editing", "true");
      await expect
        .poll(async () =>
          screen.evaluate((node) =>
            Math.round(node.getBoundingClientRect().height),
          ),
        )
        .toBe(height);
      await expect
        .poll(async () =>
          field.evaluate((node, height) => {
            const fieldRect = node.getBoundingClientRect();
            const bodyRect = document
              .querySelector(".reg-body")!
              .getBoundingClientRect();
            return (
              fieldRect.top >= bodyRect.top - 1 &&
              fieldRect.bottom <= Math.min(height + 1, bodyRect.bottom + 1)
            );
          }, height),
        )
        .toBe(true);
      await expect(field).toBeFocused();
    };
    const name = page.getByRole("textbox", { name: "Имя" });
    // Both native height sources initially remain full-sized despite focus.
    await check(name, 406);
    await page.keyboard.press("Escape");
    await expect(screen).not.toHaveAttribute("data-keyboard-editing", "true");
    await expect(name).toBeFocused();
    await name.tap();
    await check(name, 406);
    await name.fill("Демо");
    await setHostHeight(420);
    await check(name, 420);
    // Android Back can dismiss the keyboard without blurring the field.
    await setHostHeight(780);
    await expect(screen).not.toHaveAttribute("data-keyboard-editing", "true");
    await page.getByRole("button", { name: "Продолжить", exact: true }).click();
    const group = page.getByRole("textbox", { name: "Код группы" });
    await group.waitFor();
    await setHostHeight(415);
    await check(group, 415);
    await group.fill("DEMO-01");
    await page.getByRole("button", { name: "Продолжить", exact: true }).click();
    const login = page.getByLabel("Логин ЛК/СДО", { exact: true });
    await login.waitFor();
    await check(login, 415);
    await login.fill("demo-login");
    const password = page.getByLabel("Пароль ЛК/СДО", { exact: true });
    await check(password, 415);
    await password.fill("demo-password");
    await password.blur();
    await setHostHeight(780);
    await expect(screen).not.toHaveAttribute("data-keyboard-editing", "true");
    await expect
      .poll(async () =>
        screen.evaluate((node) =>
          Math.round(node.getBoundingClientRect().height),
        ),
      )
      .toBe(780);
    expect(
      Math.abs((await page.locator(".reg-logo").boundingBox())!.y - logo!.y),
    ).toBeLessThanOrEqual(1);
  });
}
