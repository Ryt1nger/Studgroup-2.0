// Only served by Vite dev during test; never imported into the production entry.
import { useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import { IdentityView } from "../../src/features/registration/IdentityView";
import { LivingMatter } from "../../src/features/registration/ui/ParticleSphere";
import {
  RegistrationFrame,
  RegistrationStepTransition,
  RegistrationTextField,
  RegistrationStatus,
  TextAction,
} from "../../src/features/registration/ui/RegistrationUi";
import { bindBrowserViewport } from "../../src/platform/browser/viewport";
import "../../src/shared/ui/tokens.css";
import "../../src/shared/ui/base.css";

const dispose = bindBrowserViewport(window, document.documentElement);
window.addEventListener("pagehide", dispose, { once: true });

function MotionProbe() {
  const [key, setKey] = useState(0);
  const [direction, setDirection] = useState<"forward" | "back">("forward");
  const [phase, setPhase] = useState<"enter" | "exit" | "idle">("enter");
  const [value, setValue] = useState("");
  return (
    <RegistrationFrame
      phase="idle"
      footer={
        <div>
          <button onClick={() => setPhase("exit")}>Выход</button>
          <button
            onClick={() => {
              setDirection("forward");
              setKey((n) => n + 1);
              setValue("");
              setPhase("enter");
            }}
          >
            Вперёд
          </button>
          <button
            onClick={() => {
              setDirection("back");
              setKey((n) => n - 1);
              setValue("");
              setPhase("enter");
            }}
          >
            Назад
          </button>
        </div>
      }
    >
      <RegistrationStepTransition
        stepKey={key}
        direction={direction}
        phase={phase}
      >
        <h1>Проверка перехода {key}</h1>
        <RegistrationTextField
          value={value}
          onChange={setValue}
          label="Тестовое поле"
          placeholder="Тест"
        />
      </RegistrationStepTransition>
    </RegistrationFrame>
  );
}

function Fixture() {
  const params = new URLSearchParams(location.search);
  const [state, setState] = useState<"name" | "loading" | "success" | "error">(
    params.has("matter") ? "loading" : "name",
  );
  const [saved, setSaved] = useState(params.has("restored") ? "Тест" : "");
  const [contextKey, setContextKey] = useState(0);
  const [authError, setAuthError] = useState(false);
  const pending = useRef<number | undefined>(undefined);
  const clearPending = () => window.clearTimeout(pending.current);
  if (state === "loading" && params.has("matter")) {
    return (
      <RegistrationFrame>
        <RegistrationStatus kind="loading">
          <LivingMatter />
        </RegistrationStatus>
        <TextAction onClick={() => setState("name")}>Назад</TextAction>
      </RegistrationFrame>
    );
  }
  return (
    <>
      {params.has("account-test") && (
        <div>
          <button
            onClick={() => {
              clearPending();
              setSaved("");
              setContextKey((value) => value + 1);
              setState("name");
            }}
          >
            Сменить тестовый аккаунт
          </button>
          <button
            onClick={() => {
              clearPending();
              setSaved("");
              setState("name");
              setAuthError(true);
            }}
          >
            Ошибка входа
          </button>
        </div>
      )}
      <IdentityView
        state={
          authError
            ? { kind: "auth-error", message: "Не удалось войти" }
            : state === "success"
              ? { kind: "saved" }
              : {
                  kind: "name",
                  contextKey,
                  initialName: saved,
                  submitting: state === "loading",
                  error:
                    state === "error" ? "Не удалось сохранить имя" : undefined,
                }
        }
        onRetry={() => {
          setSaved("");
          setContextKey((value) => value + 1);
          setState("name");
          setAuthError(false);
        }}
        onSubmit={(name) => {
          setSaved(name);
          setState("loading");
          pending.current = window.setTimeout(
            () => setState(params.has("error") ? "error" : "success"),
            350,
          );
        }}
      />
    </>
  );
}

function ReadinessProbe() {
  const [ready, setReady] = useState(false);
  const [step, setStep] = useState(1);
  return (
    <>
      <button onClick={() => setReady(true)}>Данные готовы</button>
      <RegistrationFrame
        intro
        introReady={ready}
        stepKey={step}
        phase="enter"
        footer={
          ready && (
            <button
              onClick={() => window.setTimeout(() => setStep(2), 900)}
            >
              Следующий шаг
            </button>
          )
        }
      >
        {ready && <h1>Готовый шаг {step}</h1>}
      </RegistrationFrame>
    </>
  );
}

const root = document.getElementById("root");
if (!root) throw new Error("Missing test root");
createRoot(root).render(
  new URLSearchParams(location.search).has("readiness-test") ? (
    <ReadinessProbe />
  ) : new URLSearchParams(location.search).has("motion-test") ? (
    <MotionProbe />
  ) : (
    <Fixture />
  ),
);
