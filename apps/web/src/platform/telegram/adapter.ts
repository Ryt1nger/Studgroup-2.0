import {
  hapticFeedback,
  init,
  initData,
  miniApp,
  openTelegramLink,
  retrieveLaunchParams,
  themeParams,
  viewport,
} from "@tma.js/sdk";
import { currentLaunchProof } from "./launchProof";
import type { Platform } from "../types";

// SDK 3.3.0 unbinds theme subscriptions but can leave inline variables behind.
function captureHostCss(): () => void {
  if (typeof document === "undefined") return () => {};
  const style = document.documentElement.style;
  const isHostVariable = (name: string) =>
    name.startsWith("--tg-theme-") || name.startsWith("--tg-viewport-");
  const names = () => {
    const result: string[] = [];
    for (let index = 0; index < style.length; index += 1) {
      const name = style.item(index);
      if (isHostVariable(name)) result.push(name);
    }
    return result;
  };
  const initial = new Map<string, { value: string; priority: string }>();
  for (const name of names()) {
    initial.set(name, {
      value: style.getPropertyValue(name),
      priority: style.getPropertyPriority(name),
    });
  }
  return () => {
    for (const name of names()) style.removeProperty(name);
    for (const [name, { value, priority }] of initial) {
      style.setProperty(name, value, priority);
    }
  };
}

// Locked @tma.js/bridge 2.3.3 uses "launchParams", and toolkit 1.0.4
// prefixes every storage key with "tapps/". The cached raw launch query
// contains signed initData. Keep the restored proof in SDK memory only.
// Do not clear unrelated storage or the non-secret presentation caches.
function purgeSdkLaunchCache(): boolean {
  try {
    if (typeof sessionStorage === "undefined") return true;
    sessionStorage.removeItem("tapps/launchParams");
    return sessionStorage.getItem("tapps/launchParams") === null;
  } catch {
    return false;
  }
}

// Launch parameters establish the host only; never authorize a user.
export function startTelegram(
  disposeViewport: () => void,
): Platform | undefined {
  let proof =
    typeof window === "undefined"
      ? undefined
      : currentLaunchProof(window.location.hash);
  try {
    retrieveLaunchParams();
  } catch {
    // Desktop launches can carry intact initData with missing presentation
    // parameters. Preserve the signed string only for server verification.
    if (!proof || !purgeSdkLaunchCache()) return undefined;
    return {
      kind: "telegram",
      ready: Promise.resolve("ready"),
      getLaunchProof: () => proof,
      dispose: () => {
        if (!proof) return;
        proof = undefined;
        disposeViewport();
      },
    };
  }
  const restoreHostCss = captureHostCss();
  let cleanup: (() => void) | undefined;
  let unbindTheme: (() => void) | undefined;
  let unbindViewport: (() => void) | undefined;
  let disposed = false;
  let initialized = false;

  let sdkReleased = false;
  const releaseSdk = () => {
    if (sdkReleased) return;
    sdkReleased = true;
    proof = undefined;
    try {
      unbindViewport?.();
      unbindTheme?.();
      if (initialized && themeParams.isMounted()) themeParams.unmount();
      cleanup?.();
    } finally {
      purgeSdkLaunchCache();
      restoreHostCss();
    }
  };
  const ready = (async (): Promise<"ready" | "degraded"> => {
    try {
      cleanup = init();
      initialized = true;
      initData.restore();
      proof ??= initData.raw();
      if (!proof) throw new Error("Launch proof unavailable");

      // Presentation capabilities are not authentication requirements.
      // Desktop clients may omit viewport/safe-area replies. Keep the
      // existing browser viewport fallback without discarding signed proof.
      try {
        themeParams.mount();
        unbindTheme = themeParams.bindCssVars();
      } catch {
        // Use the application's own theme defaults.
      }
      try {
        miniApp.ready();
      } catch {
        // Older hosts may not support this presentation event.
      }
      try {
        await viewport.mount({ timeout: 2000 });
        if (!disposed) unbindViewport = viewport.bindCssVars();
      } catch {
        // Browser viewport binding remains active.
      }
      if (disposed) return "degraded";
      // SDK presentation mounting may retrieve the cached launch parameters.
      // Remove them immediately after this bounded initialization, as before.
      if (!purgeSdkLaunchCache()) throw new Error("Launch cache unavailable");
      return "ready";
    } catch {
      if (!disposed && proof && purgeSdkLaunchCache()) return "ready";
      releaseSdk();
      return "degraded";
    }
  })();
  return {
    kind: "telegram",
    ready,
    getLaunchProof: () =>
      !disposed && purgeSdkLaunchCache() ? proof : undefined,
    openTelegramLink: (url) => {
      if (disposed || sdkReleased) return;
      try {
        openTelegramLink(url);
      } catch {
        window.location.assign(url);
      } finally {
        purgeSdkLaunchCache();
      }
    },
    hapticFeedback: () => {
      if (sdkReleased || disposed || !initialized) return;
      try {
        hapticFeedback.impactOccurred.ifAvailable("light");
      } catch {
        // Haptics are optional, never block an action.
      } finally {
        purgeSdkLaunchCache();
      }
    },
    dispose: () => {
      if (disposed) return;
      disposed = true;
      releaseSdk();
      disposeViewport();
    },
  };
}
