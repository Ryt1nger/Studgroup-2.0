import {
  createContext,
  useContext,
  useEffect,
  useId,
  useLayoutEffect,
  useRef,
  type ReactNode,
} from "react";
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

// Start image decoding as soon as the registration module is loaded.
const logoAssetsReady = Promise.all(
  [symbol, wordmark].map((src) => {
    const image = new Image();
    image.src = src;
    return image.decode();
  }),
).catch(() => undefined);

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

type StageProps = Pick<
  RegistrationFrameProps,
  "stepKey" | "direction" | "phase" | "interrupted"
> & { playing: boolean; revealing: boolean };
const FrameContext = createContext<StageProps | null>(null);

function RegistrationStage({
  children,
  footer,
  playing,
  revealing,
  stepKey,
  direction,
  phase,
  interrupted,
}: StageProps & Pick<RegistrationFrameProps, "children" | "footer">) {
  const bodyRef = useRef<HTMLElement>(null);
  useEffect(() => {
    const body = bodyRef.current;
    if (!body) return;
    let frame = 0;
    const revealFocused = () => {
      cancelAnimationFrame(frame);
      frame = requestAnimationFrame(() => {
        const active = document.activeElement;
        if (
          !(active instanceof HTMLElement) ||
          !body.contains(active) ||
          !active.matches("input, select, textarea, button")
        )
          return;
        const field = active.getBoundingClientRect();
        const visible = body.getBoundingClientRect();
        if (field.bottom > visible.bottom - 8) {
          body.scrollTop += field.bottom - visible.bottom + 8;
        } else if (field.top < visible.top + 8) {
          body.scrollTop += field.top - visible.top - 8;
        }
      });
    };
    const observer = new ResizeObserver(revealFocused);
    observer.observe(body);
    body.addEventListener("focusin", revealFocused);
    window.visualViewport?.addEventListener("resize", revealFocused);
    return () => {
      cancelAnimationFrame(frame);
      observer.disconnect();
      body.removeEventListener("focusin", revealFocused);
      window.visualViewport?.removeEventListener("resize", revealFocused);
    };
  }, []);
  return (
    <>
      <main
        ref={bodyRef}
        className="reg-body"
        inert={playing}
        aria-hidden={playing || undefined}
      >
        <RegistrationStepTransition
          stepKey={stepKey}
          direction={direction}
          phase={phase}
          interrupted={interrupted || !revealing}
        >
          {children}
        </RegistrationStepTransition>
      </main>
      {footer && (
        <footer
          key={stepKey}
          className="reg-footer"
          data-motion={interrupted || !revealing ? "idle" : phase}
          inert={playing}
          aria-hidden={playing || undefined}
        >
          {footer}
        </footer>
      )}
    </>
  );
}

// A screen can be mounted standalone or contribute its own body/footer to
// the persistent frame. Context is scoped to the explicit composition only.
export function RegistrationFrame(props: RegistrationFrameProps) {
  const parent = useContext(FrameContext);
  if (parent) {
    if (props.composed) throw new Error("Nested registration shell");
    return (
      <RegistrationStage
        {...parent}
        children={props.children}
        footer={props.footer}
      />
    );
  }
  return <RegistrationShell {...props} />;
}

function RegistrationShell({
  children,
  footer,
  intro = false,
  introReady = true,
  stepKey,
  direction,
  phase,
  interrupted = false,
  composed = false,
}: RegistrationFrameProps) {
  const screenRef = useRef<HTMLDivElement>(null);
  const headerRef = useRef<HTMLElement>(null);
  useLayoutEffect(() => {
    const screen = screenRef.current;
    const header = headerRef.current;
    if (!screen || !header) return;
    const measure = () => {
      // Only a pixel offset is animated. No nested viewport calc inside
      // transform: older Telegram WebViews may reject the entire transform.
      const offset = header.offsetTop + 22 - screen.clientHeight / 2;
      screen.style.setProperty("--reg-dock-offset", offset + "px");
    };
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(screen);
    observer.observe(header);
    window.addEventListener("resize", measure);
    window.visualViewport?.addEventListener("resize", measure);
    return () => {
      observer.disconnect();
      window.removeEventListener("resize", measure);
      window.visualViewport?.removeEventListener("resize", measure);
    };
  }, []);
  const motion = useRegistrationIntro(
    intro,
    interrupted,
    logoAssetsReady,
    introReady,
  );
  const stage = {
    playing: motion.phase !== "ready",
    revealing: motion.phase === "dock" || motion.phase === "ready",
    stepKey,
    direction,
    phase: phase ?? "enter",
    interrupted: motion.interrupted || interrupted,
  };
  return (
    <div
      ref={screenRef}
      className="reg-screen"
      data-intro-phase={motion.phase}
      data-motion-interrupted={stage.interrupted || undefined}
      style={motionStyle}
    >
      <header ref={headerRef} className="reg-header">
        <StudGroupLogo />
      </header>
      {composed ? (
        <FrameContext.Provider value={stage}>{children}</FrameContext.Provider>
      ) : (
        <RegistrationStage {...stage} footer={footer}>
          {children}
        </RegistrationStage>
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
