import {
  createContext,
  useContext,
  useCallback,
  useEffect,
  useId,
  useLayoutEffect,
  useRef,
  useState,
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
import { bindRegistrationKeyboard } from "./keyboardViewport";

export { RegistrationStepTransition } from "./RegistrationMotion";
export type {
  RegistrationFrameProps,
  RegistrationTextFieldProps,
  RegistrationStepTransitionProps,
  MotionDirection,
  MotionPhase,
} from "./motion";

// Wait for the actual rendered bitmaps, not just independent prefetches.
function decoded(image: HTMLImageElement): Promise<void> {
  const loaded = image.complete
    ? Promise.resolve()
    : new Promise<void>((resolve, reject) => {
        image.addEventListener("load", () => resolve(), { once: true });
        image.addEventListener("error", () => reject(new Error("Logo")), {
          once: true,
        });
      });
  return loaded.then(async () => {
    if (!image.naturalWidth) throw new Error("Logo");
    if (typeof image.decode === "function") await image.decode();
  });
}

export function StudGroupLogo({ onReady }: { onReady: () => void }) {
  const mark = useRef<HTMLDivElement>(null);
  const [status, setStatus] = useState<"loading" | "ready" | "fallback">(
    "loading",
  );
  useLayoutEffect(() => {
    const node = mark.current;
    if (!node) return;
    let active = true;
    const finish = (result: "ready" | "fallback") => {
      if (!active) return;
      active = false;
      window.clearTimeout(timer);
      setStatus(result);
      onReady();
    };
    const timer = window.setTimeout(() => finish("fallback"), 4000);
    void Promise.all(Array.from(node.querySelectorAll("img"), decoded)).then(
      () => finish("ready"),
      () => finish("fallback"),
    );
    return () => {
      active = false;
      window.clearTimeout(timer);
    };
  }, [onReady]);
  return (
    <div
      ref={mark}
      className="reg-logo"
      role="img"
      aria-label="StudGroup"
      data-logo-state={status}
    >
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
      {status === "fallback" && (
        <span className="reg-logo-text">StudGroup</span>
      )}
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
        const field = (
          active.closest(".reg-field") ?? active
        ).getBoundingClientRect();
        const visible = body.getBoundingClientRect();
        const viewport = window.visualViewport;
        const top = Math.max(visible.top, viewport?.offsetTop ?? 0);
        const bottom = Math.min(
          visible.bottom,
          (viewport?.offsetTop ?? 0) + (viewport?.height ?? innerHeight),
        );
        if (field.bottom > bottom - 8) {
          body.scrollTop += field.bottom - bottom + 8;
        } else if (field.top < top + 8) {
          body.scrollTop += field.top - top - 8;
        }
      });
    };
    const observer = new ResizeObserver(revealFocused);
    observer.observe(body);
    body.addEventListener("focusin", revealFocused);
    window.visualViewport?.addEventListener("resize", revealFocused);
    window.visualViewport?.addEventListener("scroll", revealFocused);
    return () => {
      cancelAnimationFrame(frame);
      observer.disconnect();
      body.removeEventListener("focusin", revealFocused);
      window.visualViewport?.removeEventListener("resize", revealFocused);
      window.visualViewport?.removeEventListener("scroll", revealFocused);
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
          data-direction={direction}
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
  const [logoReady, setLogoReady] = useState(false);
  const markReady = useCallback(() => setLogoReady(true), []);
  const screenRef = useRef<HTMLDivElement>(null);
  const headerRef = useRef<HTMLElement>(null);
  useLayoutEffect(() => {
    const screen = screenRef.current;
    if (screen) return bindRegistrationKeyboard(screen);
  }, []);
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
    logoReady,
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
        <StudGroupLogo onReady={markReady} />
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
  back = false,
  form,
  disabled,
  busy,
  onClick,
}: {
  children: ReactNode;
  back?: boolean;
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
        <path d={back ? "M21 12H4m7-7-7 7 7 7" : "M3 12h17m-7-7 7 7-7 7"} />
      </svg>
    </button>
  );
}

export function ActionRow({
  children,
  onPrevious,
  disabled,
}: {
  children: ReactNode;
  onPrevious?: () => void;
  disabled?: boolean;
}) {
  if (!onPrevious) return <>{children}</>;
  return (
    <div className="reg-action-row">
      <button
        type="button"
        className="reg-back"
        aria-label="Назад"
        disabled={disabled}
        onClick={onPrevious}
      >
        <svg viewBox="0 0 24 24" aria-hidden="true">
          <path d="M21 12H4m7-7-7 7 7 7" />
        </svg>
      </button>
      {children}
    </div>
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
