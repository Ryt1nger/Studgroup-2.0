import {
  init,
  initData,
  miniApp,
  retrieveLaunchParams,
  themeParams,
  viewport,
} from "@tma.js/sdk";
import type { Platform } from "../types";

// Launch parameters establish the host only; never authorize a user.
export function startTelegram(
  disposeViewport: () => void,
): Platform | undefined {
  try {
    retrieveLaunchParams();
  } catch {
    return undefined;
  }
  let cleanup: (() => void) | undefined;
  let unbindTheme: (() => void) | undefined;
  let unbindViewport: (() => void) | undefined;
  let disposed = false;
  let initialized = false;
  const mountAbort = new AbortController();
  const ready = (async (): Promise<"ready" | "degraded"> => {
    try {
      cleanup = init();
      initialized = true;
      initData.restore();
      themeParams.mount();
      unbindTheme = themeParams.bindCssVars();
      miniApp.ready();
      await viewport.mount({ timeout: 2000, signal: mountAbort.signal });
      if (disposed) {
        return "degraded";
      }
      unbindViewport = viewport.bindCssVars();
      return "ready";
    } catch {
      return "degraded";
    }
  })();
  return {
    kind: "telegram",
    ready,
    getLaunchProof: () =>
      initialized && !disposed ? initData.raw() : undefined,
    dispose: () => {
      if (disposed) return;
      disposed = true;
      unbindViewport?.();
      mountAbort.abort();
      unbindTheme?.();
      if (themeParams.isMounted()) themeParams.unmount();
      cleanup?.();
      disposeViewport();
    },
  };
}
