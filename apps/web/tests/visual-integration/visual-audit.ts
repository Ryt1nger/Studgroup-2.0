import { expect, type Locator, type Page } from "@playwright/test";

/** Test-only assertions. Use against approved real components after the SHA gate. */
export async function assertSingleFrame(page: Page) {
  for (const selector of [
    ".reg-screen",
    ".reg-header",
    ".reg-logo",
    ".reg-body",
    ".reg-body > .reg-step-motion",
  ]) {
    await expect(page.locator(selector)).toHaveCount(1);
  }
  await expect(page.locator(".reg-screen .reg-screen")).toHaveCount(0);
  await expect(
    page.locator(".reg-step-motion .reg-step-motion"),
  ).toHaveCount(0);
}

/** Equal pixels are insufficient: prove the very same header node survives. */
export async function trackLogo(page: Page) {
  await assertSingleFrame(page);
  const logo = await page.locator(".reg-logo").elementHandle();
  if (!logo) throw new Error("Missing shared logo");
  return {
    async assertUnchanged() {
      await assertSingleFrame(page);
      expect(
        await logo.evaluate(
          (node) =>
            node.isConnected && document.querySelector(".reg-logo") === node,
        ),
      ).toBe(true);
    },
    dispose: () => logo.dispose(),
  };
}

/** Install before navigation. Static host and CSP must also deny connections. */
export async function guardVisualNetwork(page: Page, origin: string) {
  const local = new URL(origin);
  if (
    local.protocol !== "http:" ||
    local.hostname !== "127.0.0.1" ||
    !local.port ||
    local.origin !== origin
  ) {
    throw new Error("Visual review requires a dedicated loopback origin");
  }
  let blocked = 0;
  await page.route("**/*", async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    const staticPath =
      url.pathname === "/tests/visual-integration/visual-review.html" ||
      /^\/assets\/[A-Za-z0-9._-]+$/.test(url.pathname);
    if (
      url.origin === origin &&
      request.method() === "GET" &&
      staticPath
    ) {
      await route.continue();
      return;
    }
    blocked++;
    await route.abort("blockedbyclient");
  });
  return () => expect(blocked).toBe(0);
}

/** Check reachable controls, not simultaneous visibility of long forms. */
export async function assertVisibleLayout(
  page: Page,
  primaryAction?: Locator,
  focusedField?: Locator,
) {
  await assertSingleFrame(page);
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= window.innerWidth + 1,
    ),
  ).toBe(true);
  for (const target of [primaryAction, focusedField]) {
    if (!target) continue;
    await expect(target).toBeInViewport();
    await expect
      .poll(() =>
        target.evaluate((node) => {
          const rect = node.getBoundingClientRect();
          const viewport = window.visualViewport;
          const top = viewport?.offsetTop ?? 0;
          const left = viewport?.offsetLeft ?? 0;
          const bottom = top + (viewport?.height ?? innerHeight);
          const right = left + (viewport?.width ?? innerWidth);
          return (
            rect.top >= top - 1 &&
            rect.bottom <= bottom + 1 &&
            rect.left >= left - 1 &&
            rect.right <= right + 1
          );
        }),
      )
      .toBe(true);
  }
  if (focusedField) await expect(focusedField).toBeFocused();
}
