import { useId, useRef, type ReactNode } from "react";
import symbol from "./assets/studgroup-symbol.png";
import wordmark from "./assets/studgroup-wordmark.png";
import {
  motionStyle,
  RegistrationStepTransition,
  useRegistrationIntro,
} from "./RegistrationMotion";
import type {
  RegistrationFrameProps,
  RegistrationTextFieldProps,
} from "./motion";
import "./registration.css";

export { RegistrationStepTransition } from "./RegistrationMotion";
export type {
  RegistrationFrameProps,
  RegistrationTextFieldProps,
  RegistrationStepTransitionProps,
  MotionDirection,
  MotionPhase,
} from "./motion";

export function StudGroupLogo() {
  return (
    <div className="reg-logo" role="img" aria-label="StudGroup">
      <div className="reg-symbol-wrap">
        <img
          className="reg-symbol-halo"
          src={symbol}
          alt=""
          aria-hidden="true"
        />
        <img className="reg-symbol" src={symbol} alt="" draggable={false} />
      </div>
      <div className="reg-word-window">
        <img className="reg-word" src={wordmark} alt="" draggable={false} />
      </div>
    </div>
  );
}

export function RegistrationFrame({
  children,
  footer,
  intro = false,
  stepKey,
  direction,
  phase,
  interrupted = false,
}: RegistrationFrameProps) {
  const motion = useRegistrationIntro(intro, interrupted);
  const playing = motion.phase !== "ready";
  return (
    <div
      className="reg-screen"
      data-intro-phase={motion.phase}
      data-motion-interrupted={motion.interrupted || undefined}
      style={motionStyle}
    >
      <header className="reg-header">
        <StudGroupLogo />
      </header>
      <main
        className="reg-body"
        inert={playing}
        aria-hidden={playing || undefined}
      >
        <RegistrationStepTransition
          stepKey={stepKey}
          direction={direction}
          phase={phase ?? (intro ? "idle" : "enter")}
          interrupted={motion.interrupted || playing}
        >
          {children}
        </RegistrationStepTransition>
      </main>
      {footer && (
        <footer
          className="reg-footer"
          inert={playing}
          aria-hidden={playing || undefined}
        >
          {footer}
        </footer>
      )}
    </div>
  );
}

export function StepHeading({
  step,
  children,
}: {
  step: number;
  children: ReactNode;
}) {
  return (
    <div className="reg-heading">
      <h1>Шаг {step}</h1>
      <p>{children}</p>
    </div>
  );
}

export function RegistrationTextField({
  value,
  onChange,
  label,
  placeholder,
  disabled,
  error,
  onFeedback,
  clearable = true,
  type = "text",
  autoComplete,
  enterKeyHint = "next",
}: RegistrationTextFieldProps) {
  const id = useId();
  const input = useRef<HTMLInputElement>(null);
  return (
    <div className="reg-field-group">
      <div className="reg-field">
        <input
          ref={input}
          id={id}
          type={type}
          aria-label={label}
          aria-invalid={!!error}
          aria-describedby={error ? id + "-error" : undefined}
          autoComplete={autoComplete}
          enterKeyHint={enterKeyHint}
          value={value}
          onChange={(event) => onChange(event.target.value)}
          placeholder={placeholder}
          disabled={disabled}
        />
        {clearable && value.length > 0 && (
          <button
            type="button"
            className="reg-clear"
            aria-label={
              label === "Имя" ? "Очистить имя" : "Очистить поле: " + label
            }
            disabled={disabled}
            onClick={() => {
              onChange("");
              onFeedback?.();
              input.current?.focus();
            }}
          >
            <svg viewBox="0 0 24 24" aria-hidden="true">
              <path d="m8 8 8 8m0-8-8 8" />
            </svg>
          </button>
        )}
      </div>
      {error && (
        <p id={id + "-error"} className="reg-error reg-enter" role="alert">
          {error}
        </p>
      )}
    </div>
  );
}

export function NameField(
  props: Omit<
    RegistrationTextFieldProps,
    | "label"
    | "placeholder"
    | "type"
    | "autoComplete"
    | "enterKeyHint"
    | "clearable"
  >,
) {
  return (
    <RegistrationTextField
      {...props}
      label="Имя"
      placeholder="Введите имя"
      autoComplete="given-name"
      enterKeyHint="go"
    />
  );
}

export function PrimaryAction({
  children,
  form,
  disabled,
  busy,
  onClick,
}: {
  children: ReactNode;
  form?: string;
  disabled?: boolean;
  busy?: boolean;
  onClick?: () => void;
}) {
  return (
    <button
      className="reg-primary"
      type={form ? "submit" : "button"}
      form={form}
      disabled={disabled || busy}
      aria-busy={busy || undefined}
      onClick={onClick}
    >
      <span>{children}</span>
      <svg viewBox="0 0 24 24" aria-hidden="true">
        <path d="M3 12h17m-7-7 7 7-7 7" />
      </svg>
    </button>
  );
}

export function TextAction({
  children,
  onClick,
}: {
  children: ReactNode;
  onClick: () => void;
}) {
  return (
    <button type="button" className="reg-text-action" onClick={onClick}>
      {children}
    </button>
  );
}

export function RegistrationStatus({
  kind,
  children,
}: {
  kind: "loading" | "success" | "error";
  children: ReactNode;
}) {
  return (
    <div
      className="reg-status reg-enter"
      role={kind === "error" ? "alert" : "status"}
      aria-busy={kind === "loading" || undefined}
    >
      {kind === "success" && (
        <svg viewBox="0 0 24 24" aria-hidden="true">
          <path d="m4 12 5 5L20 6" />
        </svg>
      )}
      {children}
    </div>
  );
}
