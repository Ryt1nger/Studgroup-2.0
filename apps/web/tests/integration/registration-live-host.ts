import { emitEvent, mockTelegramEnv } from "@tma.js/sdk";

const proof = (window as Window & { syntheticLaunch?: string }).syntheticLaunch;
if (
  import.meta.env.MODE !== "registration-test" ||
  !proof ||
  location.origin !== "https://registration.test:5443"
)
  throw new Error("Isolated test only");
const theme = { bg_color: "#ffffff", text_color: "#000000" } as const;
const insets = { left: 0, top: 0, right: 0, bottom: 0 };
history.replaceState(null, "", "/");
mockTelegramEnv({
  launchParams: new URLSearchParams({
    tgWebAppThemeParams: JSON.stringify(theme),
    tgWebAppData: proof,
    tgWebAppVersion: "8.0",
    tgWebAppPlatform: "android",
  }),
  onEvent(event) {
    if (event.name === "web_app_request_theme")
      emitEvent("theme_changed", { theme_params: theme });
    else if (event.name === "web_app_request_viewport")
      emitEvent("viewport_changed", {
        height: innerHeight,
        width: innerWidth,
        is_expanded: true,
        is_state_stable: true,
      });
    else if (event.name === "web_app_request_safe_area")
      emitEvent("safe_area_changed", insets);
    else if (event.name === "web_app_request_content_safe_area")
      emitEvent("content_safe_area_changed", insets);
  },
});
void import("../../src/main");
