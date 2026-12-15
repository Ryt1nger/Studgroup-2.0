import { useLayoutEffect, useRef, useState, type CSSProperties } from "react";
import {
  registrationMotion,
  type RegistrationStepTransitionProps,
} from "./motion";

export type IntroPhase =
  | "initial"
  | "icon"
  | "word"
  | "hold"
  | "dock"
  | "ready";

// One intro per app instance; never replay when the session or step changes.
let introClaimed = false;

export function useRegistrationIntro(
  requested: boolean,
  interrupted: boolean,
  assetsReady?: Promise<unknown>,
  contentReady = true,
) {
  const claimedHere = useRef(false);
  const [phase, setPhase] = useState<IntroPhase>(() => {
    if (!requested || introClaimed || interrupted) return "ready";
    return document.hidden ||
      window.matchMedia("(prefers-reduced-motion: reduce)").matches
      ? "hold"
      : "initial";
  });
  const completed = useRef(phase === "ready");
  const [snapped, setSnapped] = useState(false);

  // The logo reveal runs independently of the network. Its last phase is a
  // stationary, fully revealed logo, not a timed transition into empty UI.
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
    const timers: number[] = [];
    let cancelled = false;
    let started = false;
    const cleanup = () => {
      cancelled = true;
      timers.forEach(window.clearTimeout);
      reduced.removeEventListener("change", onReduced);
      document.removeEventListener("visibilitychange", onVisibility);
    };
    const snap = () => {
      if (cancelled) return;
      cleanup();
      setSnapped(true);
      setPhase((current) =>
        current === "dock" || current === "ready" ? "ready" : "hold",
      );
    };
    const onReduced = () => {
      if (reduced.matches) snap();
    };
    const onVisibility = () => {
      if (document.hidden) snap();
    };
    if (reduced.matches || document.hidden) {
      snap();
      return cleanup;
    }
    const schedule = (ms: number, next: IntroPhase) => {
      timers.push(
        window.setTimeout(() => {
          if (!cancelled) setPhase(next);
        }, ms),
      );
    };
    const start = () => {
      if (cancelled || started) return;
      started = true;
      schedule(registrationMotion.iconAt, "icon");
      schedule(registrationMotion.wordAt, "word");
      schedule(registrationMotion.dockAt, "hold");
    };
    if (assetsReady) {
      timers.push(window.setTimeout(start, 500));
      void assetsReady.then(start, start);
    } else start();
    reduced.addEventListener("change", onReduced);
    document.addEventListener("visibilitychange", onVisibility);
    return cleanup;
  }, [requested, interrupted, assetsReady]);

  // Both readiness gates must be satisfied: the brand reveal has finished
  // and a real, server-confirmed screen is mounted behind it. Two frames
  // allow the already-mounted screen to settle before the dock movement.
  useLayoutEffect(() => {
    if (!requested || interrupted || phase !== "hold" || !contentReady)
      return;
    if (
      snapped ||
      document.hidden ||
      window.matchMedia("(prefers-reduced-motion: reduce)").matches
    ) {
      setPhase("ready");
      return;
    }
    let second = 0;
    const first = requestAnimationFrame(() => {
      second = requestAnimationFrame(() => setPhase("dock"));
    });
    return () => {
      cancelAnimationFrame(first);
      cancelAnimationFrame(second);
    };
  }, [requested, interrupted, phase, contentReady, snapped]);

  useLayoutEffect(() => {
    if (phase === "ready") {
      completed.current = true;
      return;
    }
    if (phase !== "dock") return;
    const timer = window.setTimeout(
      () => setPhase("ready"),
      registrationMotion.dockDuration,
    );
    return () => window.clearTimeout(timer);
  }, [phase]);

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
