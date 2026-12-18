import { emitEvent, mockTelegramEnv } from "@tma.js/sdk";
import { startTelegram } from "../../src/platform/telegram/adapter";

export async function exerciseTelegramHost(desktop = false) {
  const calls: string[] = [];
  const theme = { bg_color: "#112233", text_color: "#ffffff" } as const;
  const insets = { left: 0, top: 12, right: 0, bottom: 8 };
  const proof = new URLSearchParams({
    user: JSON.stringify({ id: 1, first_name: "Synthetic" }),
    hash: "0".repeat(64),
    signature: "test",
    auth_date: "1700000000",
  }).toString();
  mockTelegramEnv({
    launchParams: new URLSearchParams({
      tgWebAppThemeParams: JSON.stringify(theme),
      tgWebAppData: proof,
      tgWebAppVersion: "8.0",
      tgWebAppPlatform: desktop ? "macos" : "android",
    }),
    onEvent(event) {
      calls.push(event.name);
      if (event.name === "web_app_request_theme") {
        emitEvent("theme_changed", { theme_params: theme });
      } else if (event.name === "web_app_request_viewport" && !desktop) {
        emitEvent("viewport_changed", {
          height: 600,
          width: 360,
          is_expanded: true,
          is_state_stable: true,
        });
      } else if (event.name === "web_app_request_safe_area") {
        emitEvent("safe_area_changed", insets);
      } else if (event.name === "web_app_request_content_safe_area") {
        emitEvent("content_safe_area_changed", insets);
      }
    },
  });
  const launchCacheBeforeMount =
    sessionStorage.getItem("tapps/launchParams") !== null;
  let browserDisposals = 0;
  const platform = startTelegram(() => {
    browserDisposals += 1;
  });
  const result = await platform?.ready;
  const root = document.documentElement.style;
  const css = (name: string) => root.getPropertyValue(name).trim();
  const before = {
    theme: css("--tg-theme-bg-color"),
    height: css("--tg-viewport-height"),
    safeTop: css("--tg-viewport-safe-area-inset-top"),
  };
  const proofAvailable = platform?.getLaunchProof() === proof;
  const storageAudit = Object.keys(sessionStorage)
    .sort()
    .map((key) => ({
      key,
      launchCache: /tgWebAppData|auth_date|auth%5Fdate/i.test(
        sessionStorage.getItem(key) ?? "",
      ),
    }));
  platform?.dispose();
  platform?.dispose();
  emitEvent("viewport_changed", {
    height: 500,
    width: 360,
    is_expanded: true,
    is_state_stable: true,
  });
  emitEvent("theme_changed", { theme_params: { bg_color: "#556677" } });
  return {
    result,
    kind: platform?.kind,
    proofAvailable,
    storageAudit,
    launchCacheBeforeMount,
    calls,
    before,
    after: {
      theme: css("--tg-theme-bg-color"),
      height: css("--tg-viewport-height"),
      safeTop: css("--tg-viewport-safe-area-inset-top"),
    },
    proofCleared: platform?.getLaunchProof() === undefined,
    browserDisposals,
  };
}
