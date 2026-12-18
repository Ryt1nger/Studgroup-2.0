import { beforeEach, describe, expect, it, vi } from "vitest";
import { startTelegram } from "./adapter";

const sdk = vi.hoisted(() => ({
  launch: vi.fn(),
  init: vi.fn(),
  restore: vi.fn(),
  raw: vi.fn(),
  themeMount: vi.fn(),
  themeBind: vi.fn(),
  themeMounted: vi.fn(),
  themeUnmount: vi.fn(),
  viewportMount: vi.fn<(options: { timeout: number }) => Promise<void>>(),
  viewportBind: vi.fn(),
  ready: vi.fn(),
  haptic: vi.fn(),
  open: vi.fn(),
}));

vi.mock("@tma.js/sdk", () => ({
  retrieveLaunchParams: sdk.launch,
  openTelegramLink: sdk.open,
  init: sdk.init,
  initData: { restore: sdk.restore, raw: sdk.raw },
  themeParams: {
    mount: sdk.themeMount,
    bindCssVars: sdk.themeBind,
    isMounted: sdk.themeMounted,
    unmount: sdk.themeUnmount,
  },
  viewport: {
    mount: sdk.viewportMount,
    bindCssVars: sdk.viewportBind,
  },
  miniApp: { ready: sdk.ready },
  hapticFeedback: { impactOccurred: { ifAvailable: sdk.haptic } },
}));

describe("Telegram host adapter", () => {
  beforeEach(() => {
    vi.resetAllMocks();
    sdk.viewportMount.mockResolvedValue(undefined);
    sdk.raw.mockReturnValue("synthetic-launch-proof");
    sdk.themeMounted.mockReturnValue(true);
  });

  it("does not initialize the SDK in a normal browser", () => {
    sdk.launch.mockImplementation(() => {
      throw new Error("Missing launch parameters");
    });
    expect(startTelegram(vi.fn())).toBeUndefined();
    expect(sdk.init).not.toHaveBeenCalled();
  });

  it("binds host state and disposes resources once", async () => {
    const cleanup = vi.fn();
    const unbindTheme = vi.fn();
    const unbindViewport = vi.fn();
    const disposeBrowser = vi.fn();
    sdk.init.mockReturnValue(cleanup);
    sdk.themeBind.mockReturnValue(unbindTheme);
    sdk.viewportBind.mockReturnValue(unbindViewport);
    const platform = startTelegram(disposeBrowser);
    expect(platform?.kind).toBe("telegram");
    await expect(platform?.ready).resolves.toBe("ready");
    expect(platform?.getLaunchProof()).toBe("synthetic-launch-proof");
    expect(sdk.ready).toHaveBeenCalledOnce();
    expect(sdk.viewportBind).toHaveBeenCalledOnce();
    platform?.dispose();
    platform?.dispose();
    expect(platform?.getLaunchProof()).toBeUndefined();
    expect(cleanup).toHaveBeenCalledOnce();
    expect(unbindTheme).toHaveBeenCalledOnce();
    expect(unbindViewport).toHaveBeenCalledOnce();
    expect(disposeBrowser).toHaveBeenCalledOnce();
  });

  it("uses native Telegram navigation while the host is active", async () => {
    const host = startTelegram(vi.fn());
    await host?.ready;
    const url = "https://t.me/StudyBot?startgroup=fixture";
    host?.openTelegramLink?.(url);
    expect(sdk.open).toHaveBeenCalledWith(url);
    host?.dispose();
    host?.openTelegramLink?.(url);
    expect(sdk.open).toHaveBeenCalledOnce();
  });

  it("uses optional haptics only while the host is active", async () => {
    const platform = startTelegram(vi.fn());
    await expect(platform?.ready).resolves.toBe("ready");
    platform?.hapticFeedback?.();
    expect(sdk.haptic).toHaveBeenCalledWith("light");
    sdk.haptic.mockImplementationOnce(() => {
      throw new Error("Unsupported host");
    });
    expect(() => platform?.hapticFeedback?.()).not.toThrow();
    platform?.dispose();
    platform?.hapticFeedback?.();
    expect(sdk.haptic).toHaveBeenCalledTimes(2);
  });

  it("keeps signed proof when optional desktop viewport events time out", async () => {
    sdk.viewportMount.mockRejectedValue(new Error("Timeout"));
    const cleanup = vi.fn();
    const unbindTheme = vi.fn();
    sdk.init.mockReturnValue(cleanup);
    sdk.themeBind.mockReturnValue(unbindTheme);
    const platform = startTelegram(vi.fn());
    await expect(platform?.ready).resolves.toBe("ready");
    expect(sdk.viewportBind).not.toHaveBeenCalled();
    expect(platform?.getLaunchProof()).toBe("synthetic-launch-proof");
    expect(cleanup).not.toHaveBeenCalled();
    platform?.dispose();
    expect(platform?.getLaunchProof()).toBeUndefined();
    expect(cleanup).toHaveBeenCalledOnce();
    expect(unbindTheme).toHaveBeenCalledOnce();
  });

  it("never treats missing proof as a ready host", async () => {
    sdk.raw.mockReturnValue(undefined);
    const platform = startTelegram(vi.fn());
    await expect(platform?.ready).resolves.toBe("degraded");
    expect(platform?.getLaunchProof()).toBeUndefined();
    expect(sdk.viewportMount).not.toHaveBeenCalled();
    platform?.dispose();
  });

  it("keeps proof when optional theme setup or ready event fails", async () => {
    sdk.themeMount.mockImplementation(() => {
      throw new Error("Unsupported theme");
    });
    sdk.ready.mockImplementation(() => {
      throw new Error("Unsupported ready event");
    });
    const platform = startTelegram(vi.fn());
    await expect(platform?.ready).resolves.toBe("ready");
    expect(platform?.getLaunchProof()).toBe("synthetic-launch-proof");
    platform?.dispose();
  });

  it("does not bind a viewport that resolves after disposal", async () => {
    let complete: (() => void) | undefined;
    sdk.viewportMount.mockImplementation(
      () =>
        new Promise((resolve) => {
          complete = resolve;
        }),
    );
    const platform = startTelegram(vi.fn());
    platform?.dispose();
    complete?.();
    await expect(platform?.ready).resolves.toBe("degraded");
    expect(sdk.viewportBind).not.toHaveBeenCalled();
  });
});

it("keeps the original proof if the SDK clears its cache after startup", async () => {
  sdk.launch.mockReturnValue(undefined);
  sdk.init.mockReturnValue(undefined);
  sdk.restore.mockReturnValue(undefined);
  sdk.viewportMount.mockResolvedValue(undefined);
  sdk.raw.mockReturnValueOnce("current-proof").mockReturnValue(undefined);
  const platform = startTelegram(vi.fn());
  expect(await platform?.ready).toBe("ready");
  expect(platform?.getLaunchProof()).toBe("current-proof");
  platform?.dispose();
  expect(platform?.getLaunchProof()).toBeUndefined();
});

it("recovers a desktop fragment when optional launch metadata fails", async () => {
  const raw = "user=%7B%7D&auth_date=123&hash=example";
  vi.stubGlobal("window", {
    location: { hash: "#tgWebAppData=" + encodeURIComponent(raw) },
  });
  try {
    sdk.launch.mockImplementationOnce(() => {
      throw new Error("theme unavailable");
    });
    const dispose = vi.fn();
    const host = startTelegram(dispose);
    expect(await host?.ready).toBe("ready");
    expect(host?.getLaunchProof()).toBe(raw);
    host?.dispose();
    expect(host?.getLaunchProof()).toBeUndefined();
    expect(dispose).toHaveBeenCalledOnce();
  } finally {
    vi.unstubAllGlobals();
  }
});
