import type { ReactNode } from "react";

/** Presentation only. Never derive step or authorization from animation state. */
export type MotionDirection = "forward" | "back";
export type MotionPhase = "enter" | "exit" | "idle";

export const registrationMotion = {
  iconAt: 50,
  wordAt: 440,
  dockAt: 1180,
  iconDuration: 380,
  revealDuration: 700,
  dockDuration: 520,
  enterDuration: 380,
  exitDuration: 160,
  ease: "cubic-bezier(.22,1,.36,1)",
  revealEase: "cubic-bezier(.28,.78,.26,1)",
} as const;

export interface RegistrationStepTransitionProps {
  children: ReactNode;
  stepKey?: string | number;
  direction?: MotionDirection;
  phase?: MotionPhase;
  interrupted?: boolean;
}

export interface RegistrationFrameProps {
  children: ReactNode;
  footer?: ReactNode;
  /** One persistent shell for screens which supply their own frame slots. */
  composed?: boolean;
  /** Only request on the first step; playback is once per mounted app instance. */
  intro?: boolean;
  /** Keep the fully revealed logo centered until the initial view is ready. */
  introReady?: boolean;
  stepKey?: string | number;
  direction?: MotionDirection;
  phase?: MotionPhase;
  interrupted?: boolean;
}

export interface RegistrationTextFieldProps {
  value: string;
  onChange: (value: string) => void;
  label: string;
  placeholder?: string;
  disabled?: boolean;
  error?: string;
  onFeedback?: () => void;
  clearable?: boolean;
  type?: "text" | "password";
  autoComplete?: string;
  enterKeyHint?:
    | "enter"
    | "done"
    | "go"
    | "next"
    | "previous"
    | "search"
    | "send";
}
