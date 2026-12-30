import { describe, expect, it } from "vitest";
import { keyboardHeight } from "./keyboardViewport";

const base = {
  baseline: 780,
  browser: 780,
  coarse: true,
  observedShrink: false,
};

describe("registration keyboard viewport", () => {
  it("uses the Telegram height if Android WebView does not resize", () => {
    expect(keyboardHeight({ ...base, host: 420 })).toEqual({
      height: 420,
      observedShrink: true,
    });
  });
  it("prefers the browser measurement over stale host height", () => {
    expect(keyboardHeight({ ...base, browser: 410, host: 780 }).height).toBe(
      410,
    );
  });
  it("uses the native virtual keyboard rectangle without double shrinking", () => {
    expect(
      keyboardHeight({ ...base, virtualKeyboardTop: 390, browser: 400 }).height,
    ).toBe(390);
  });
  it("reserves space only on touch devices if no keyboard measurement exists", () => {
    expect(keyboardHeight(base).height).toBe(406);
    expect(
      keyboardHeight({ ...base, coarse: false, host: 420 }).height,
    ).toBeUndefined();
  });
  it("restores full layout when a measured keyboard closes without a blur", () => {
    expect(
      keyboardHeight({ ...base, observedShrink: true }).height,
    ).toBeUndefined();
  });
});
