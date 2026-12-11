import { bindBrowserViewport } from "./browser/viewport";
import { startTelegram } from "./telegram/adapter";
import type { Platform } from "./types";

export function startPlatform(): Platform {
  const dispose = bindBrowserViewport(window, document.documentElement);
  return (
    startTelegram(dispose) ?? {
      kind: "browser",
      ready: Promise.resolve("ready"),
      getLaunchProof: () => undefined,
      dispose,
    }
  );
}
