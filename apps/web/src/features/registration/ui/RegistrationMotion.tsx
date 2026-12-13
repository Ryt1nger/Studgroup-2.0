import { useLayoutEffect, useRef, useState, type CSSProperties } from "react";
import {
  registrationMotion,
  type RegistrationStepTransitionProps,
} from "./motion";

export type IntroPhase = "initial" | "icon" | "word" | "dock" | "ready";

// App-instance memory only. Remounting a step, switching account or
// reconnecting must not replay the decorative intro or retain old fields.
let introClaimed = false;

export function useRegistrationIntro(requested: boolean, interrupted: boolean) {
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
  useLayoutEffect(() => {
    if (!requested || completed.current) {
      if (requested) introClaimed = true;
      return;
    }
    if (interrupted || (introClaimed && !claimedHere.current)) {
      completed.current = true;
      setPhase("ready");
      return;
    }
    introClaimed = true;
    claimedHere.current = true;
    const reduced = window.matchMedia("(prefers-reduced-motion: reduce)");
    const viewport = window.visualViewport;
    const height = viewport?.height ?? window.innerHeight;
    const timers: number[] = [];
    let cancelled = false;
    const clear = () => {
      cancelled = true;
      timers.forEach(window.clearTimeout);
    };
    const finish = () => {
      clear();
      completed.current = true;
      setPhase("ready");
    };
    const onVisibility = () => {
      if (document.hidden) finish();
    };
    const onResize = () => {
      if ((viewport?.height ?? window.innerHeight) < height - 80) finish();
    };
    if (reduced.matches || document.hidden || height < 400) {
      finish();
      return clear;
    }
    // A single continuous DOM composition; timers control only visual phases.
    const schedule = (ms: number, next: IntroPhase) => {
      timers.push(window.setTimeout(() => {
        if (!cancelled) {
          if (next === "ready") completed.current = true;
          setPhase(next);
        }
      }, ms));
    };
    schedule(registrationMotion.iconAt, "icon");
    schedule(registrationMotion.wordAt, "word");
    schedule(registrationMotion.dockAt, "dock");
    schedule(registrationMotion.readyAt, "ready");
    const onReduced = () => {
      if (reduced.matches) finish();
    };
    reduced.addEventListener("change", onReduced);
    document.addEventListener("visibilitychange", onVisibility);
    viewport?.addEventListener("resize", onResize);
    window.addEventListener("resize", onResize);
    return () => {
      clear();
      reduced.removeEventListener("change", onReduced);
      document.removeEventListener("visibilitychange", onVisibility);
      viewport?.removeEventListener("resize", onResize);
      window.removeEventListener("resize", onResize);
    };
    // One schedule per mount. Phase updates must not restart the timeline.
    // The effect is re-run only for explicit interruption or request change.
  }, [requested, interrupted]);
  return !requested || interrupted ? "ready" : phase;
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
    >
      {children}
    </div>
  );
}
