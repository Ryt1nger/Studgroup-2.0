/** Keep focused registration inputs inside Telegram's actual usable window.
 * Some Android WebViews overlay the IME without updating visualViewport. */
const textInput = (node: Element | null): boolean =>
  node instanceof HTMLElement &&
  node.matches(
    'textarea:not([readonly]), input:not([readonly]):not([disabled]):not([type="checkbox"]):not([type="radio"]):not([type="button"]):not([type="submit"]):not([type="hidden"]):not([type="reset"])',
  );

type ViewportSample = {
  baseline: number;
  browser: number;
  host?: number;
  virtualKeyboardTop?: number;
  coarse: boolean;
  observedShrink: boolean;
};

export function keyboardHeight(sample: ViewportSample): {
  height: number | undefined;
  observedShrink: boolean;
} {
  const { baseline, browser, host, virtualKeyboardTop, coarse } = sample;
  // An old collapsed host viewport is not a layout constraint unless editing
  // on a touch device. Do not apply it to desktop or an unfocused screen.
  const candidates = [browser];
  if (coarse && host && host >= 120) candidates.push(host);
  if (virtualKeyboardTop && virtualKeyboardTop >= 100)
    candidates.push(virtualKeyboardTop);
  const measured = Math.min(...candidates);
  const shrunk = baseline - measured > 72;
  if (shrunk) return { height: measured, observedShrink: true };
  if (!coarse || sample.observedShrink) {
    // Android Back can dismiss the IME without blurring its input.
    return { height: undefined, observedShrink: sample.observedShrink };
  }
  // Conservative fallback only while editing on a touch host that provides
  // neither a visual nor usable native keyboard measurement. Prefer actual
  // measurements as soon as the resize event arrives.
  return {
    height: Math.min(browser, Math.max(130, Math.round(baseline * 0.52))),
    observedShrink: false,
  };
}

type VirtualKeyboard = EventTarget & { boundingRect?: DOMRectReadOnly };

export function bindRegistrationKeyboard(screen: HTMLElement): () => void {
  const root = document.documentElement;
  const visual = window.visualViewport;
  const vk = (navigator as Navigator & { virtualKeyboard?: VirtualKeyboard })
    .virtualKeyboard;
  const touch = window.matchMedia("(pointer: coarse)");
  const browserHeight = () =>
    Math.min(innerHeight, visual?.height ?? innerHeight);
  let baseline = browserHeight();
  let editing = false;
  let observedShrink = false;
  let frame = 0;
  let dismissed = false;
  const dismiss = () => {
    dismissed = true;
    schedule();
  };
  const interact = (e: Event) => {
    if (textInput(e.target as Element)) {
      dismissed = false;
      observedShrink = false;
      schedule();
    } else if (editing) dismiss();
  };
  const back = (e: KeyboardEvent) => {
    if (
      editing &&
      (e.key === "Escape" || e.key === "GoBack" || e.key === "BrowserBack")
    )
      dismiss();
  };
  const nativeChange = () => {
    dismissed = vk?.boundingRect?.height === 0;
    schedule();
  };
  const clear = () => {
    screen.removeAttribute("data-keyboard-editing");
    screen.style.removeProperty("height");
  };
  const sync = () => {
    frame = 0;
    const active = document.activeElement;
    const browser = browserHeight();
    if (!active || !screen.contains(active) || !textInput(active)) {
      editing = false;
      dismissed = false;
      observedShrink = false;
      baseline = browser;
      clear();
      return;
    }
    if (dismissed) {
      clear();
      return;
    }
    if (!editing) {
      editing = true;
      observedShrink = false;
    }
    const hostValue = getComputedStyle(root).getPropertyValue(
      "--tg-viewport-height",
    );
    const host = hostValue.trim().endsWith("px")
      ? Number.parseFloat(hostValue)
      : undefined;
    const rect = vk?.boundingRect;
    const result = keyboardHeight({
      baseline,
      browser,
      host,
      virtualKeyboardTop: rect && rect.height > 0 ? rect.top : undefined,
      coarse:
        touch.matches || (navigator.maxTouchPoints > 0 && innerWidth <= 750),
      observedShrink,
    });
    observedShrink = result.observedShrink;
    if (result.height === undefined) clear();
    else {
      screen.dataset.keyboardEditing = "true";
      const height = `${Math.floor(result.height)}px`;
      if (screen.style.height !== height) screen.style.height = height;
    }
  };
  const schedule = () => {
    if (!frame) frame = requestAnimationFrame(sync);
  };
  // Telegram SDK publishes viewportChanged via root CSS variables; Android
  // can update those while the browser still reports the full layout height.
  const observer = new MutationObserver(schedule);
  observer.observe(root, { attributes: true, attributeFilter: ["style"] });
  screen.addEventListener("focusin", interact);
  screen.addEventListener("pointerdown", interact, true);
  window.addEventListener("keyup", back);
  screen.addEventListener("focusout", schedule);
  window.addEventListener("resize", schedule);
  visual?.addEventListener("resize", schedule);
  visual?.addEventListener("scroll", schedule);
  vk?.addEventListener("geometrychange", nativeChange);
  touch.addEventListener("change", schedule);
  sync();
  return () => {
    cancelAnimationFrame(frame);
    observer.disconnect();
    screen.removeEventListener("focusin", interact);
    screen.removeEventListener("pointerdown", interact, true);
    window.removeEventListener("keyup", back);
    screen.removeEventListener("focusout", schedule);
    window.removeEventListener("resize", schedule);
    visual?.removeEventListener("resize", schedule);
    visual?.removeEventListener("scroll", schedule);
    vk?.removeEventListener("geometrychange", nativeChange);
    touch.removeEventListener("change", schedule);
    clear();
  };
}
