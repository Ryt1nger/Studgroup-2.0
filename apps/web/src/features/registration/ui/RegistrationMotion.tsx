import { useLayoutEffect, useRef, useState, type CSSProperties } from "react";
import {
  registrationMotion,
  type RegistrationStepTransitionProps,
} from "./motion";

export type IntroPhase = "initial" | "icon" | "word" | "dock" | "ready";

// App-instance memory only. Remounting a step, switching account or
// reconnecting must not replay the decorative intro or retain old fields.
let introClaimed = false;

export function useRegistrationIntro(
  requested: boolean,
  interrupted: boolean,
  assetsReady?: Promise<unknown>,
) {
  const claimedHere = useRef(false);
  const [phase, setPhase] = useState<IntroPhase>(() =>
    requested &&
    !introClaimed &&
    !interrupted &&
    !document.hidden &&
    !window.matchMedia("(prefers-reduced-motion: reduce)").matches
      ? "initial"
      : "ready",
  );
  const completed = useRef(phase === "ready");
  const [snapped, setSnapped] = useState(false);
  useLayoutEffect(() => {
    if (!requested || completed.current) {
      if (requested) introClaimed = true;
      return;
    }
    if (interrupted || (introClaimed && !claimedHere.current)) {
      completed.current = true;
      setSnapped(true);
      setPhase("ready");
      return;
    }
    introClaimed = true;
    claimedHere.current = true;
    const reduced = window.matchMedia("(prefers-reduced-motion: reduce)");
    const timers: number[] = [];
    let cancelled = false;
    const cleanup = () => {
      cancelled = true;
      timers.forEach(window.clearTimeout);
      reduced.removeEventListener("change", onReduced);
      document.removeEventListener("visibilitychange", onVisibility);
    };
    const finish = (snap: boolean) => {
      if (cancelled) return;
      cleanup();
      completed.current = true;
      if (snap) setSnapped(true);
      setPhase("ready");
    };
    const onVisibility = () => {
      if (document.hidden) finish(true);
    };
    const onReduced = () => {
      if (reduced.matches) finish(true);
    };
    if (reduced.matches || document.hidden) {
      finish(true);
      return cleanup;
    }
    // A single continuous DOM composition; timers control only visual phases.
    const schedule = (ms: number, next: IntroPhase) => {
      timers.push(
        window.setTimeout(() => {
          if (cancelled) return;
          if (next === "ready") finish(false);
          else setPhase(next);
        }, ms),
      );
    };
    // Decode the logo before starting its timeline. A bounded fallback avoids
    // hanging on asset errors; late viewport replies do not cancel the intro.
    let started = false;
    const start = () => {
      if (cancelled || started) return;
      started = true;
      schedule(registrationMotion.iconAt, "icon");
      schedule(registrationMotion.wordAt, "word");
      schedule(registrationMotion.dockAt, "dock");
      schedule(registrationMotion.readyAt, "ready");
    };
    if (assetsReady) {
      timers.push(window.setTimeout(start, 500));
      void assetsReady.then(start, start);
    } else start();
    reduced.addEventListener("change", onReduced);
    document.addEventListener("visibilitychange", onVisibility);
    return cleanup;
    // One schedule per mount. Phase updates must not restart the timeline.
    // The effect is re-run only for explicit interruption or request change.
  }, [requested, interrupted, assetsReady]);
  return {
    phase: !requested || interrupted ? ("ready" as const) : phase,
    interrupted: interrupted || snapped,
  };
}

export const motionStyle = {
  "--reg-easing": registrationMotion.ease,
  "--reg-reveal-easing": registrationMotion.revealEase,
  "--reg-enter-duration": registrationMotion.enterDuration + "ms",
  "--reg-exit-duration": registrationMotion.exitDuration + "ms",
  "--reg-icon-duration": registrationMotion.iconDuration + "ms",
  "--reg-reveal-duration": registrationMotion.revealDuration + "ms",
  "--reg-dock-duration": registrationMotion.dockDuration + "ms",
} as CSSProperties;

export function RegistrationStepTransition({
  children,
  stepKey,
  direction = "forward",
  phase = "enter",
  interrupted = false,
}: RegistrationStepTransitionProps) {
  // A changed key discards the outgoing DOM synchronously. An optional exit
  // is controlled by the owner; never retain an old profile for animation.
  return (
    <div
      key={stepKey}
      className="reg-content reg-step-motion"
      data-direction={direction}
      data-motion={interrupted ? "idle" : phase}
      inert={!interrupted && phase === "exit" ? true : undefined}
      aria-hidden={!interrupted && phase === "exit" ? true : undefined}
    >
      {children}
    </div>
  );
}
