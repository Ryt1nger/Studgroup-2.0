import { useId, useRef, type ReactNode } from "react";
import "./registration.css";

export function StudGroupLogo() {
  return (
    <div className="reg-logo" aria-label="StudGroup">
      <svg viewBox="0 0 42 28" aria-hidden="true">
        <path
          d="M7 12 13 5Q17 0 23 0H41Q44 0 41 4L38 8H24Q21 8 18 11L14 15H8Q4 15 7 12Z"
          fill="currentColor"
        />
        <path
          d="M35 16 29 23Q25 28 19 28H1Q-2 28 1 24L4 20H18Q21 20 24 17L28 13H34Q38 13 35 16Z"
          fill="currentColor"
        />
      </svg>
      <span>StudGroup</span>
    </div>
  );
}

export function RegistrationFrame({
  children,
  footer,
}: {
  children: ReactNode;
  footer?: ReactNode;
}) {
  return (
    <div className="reg-screen">
      <header className="reg-header">
        <StudGroupLogo />
      </header>
      <main className="reg-body">
        <div className="reg-content reg-enter">{children}</div>
      </main>
      {footer && <footer className="reg-footer">{footer}</footer>}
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

export function NameField({
  value,
  onChange,
  disabled,
  error,
  onFeedback,
}: {
  value: string;
  onChange: (value: string) => void;
  disabled?: boolean;
  error?: string;
  onFeedback?: () => void;
}) {
  const id = useId();
  const input = useRef<HTMLInputElement>(null);
  return (
    <div className="reg-field-group">
      <div className="reg-field">
        <input
          ref={input}
          id={id}
          aria-label="Имя"
          aria-invalid={!!error}
          aria-describedby={error ? id + "-error" : undefined}
          autoComplete="given-name"
          enterKeyHint="go"
          value={value}
          onChange={(event) => onChange(event.target.value)}
          placeholder="Введите имя"
          disabled={disabled}
        />
        <button
          type="button"
          className="reg-clear"
          aria-label="Очистить имя"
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
      </div>
      {error && (
        <p id={id + "-error"} className="reg-error reg-enter" role="alert">
          {error}
        </p>
      )}
    </div>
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
