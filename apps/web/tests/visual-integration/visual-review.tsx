// Explicit local-only visual review. Not a controller, auth or API adapter.
import { useState } from "react";
import { createRoot } from "react-dom/client";
import { NameStep } from "../../src/features/registration/NameStep";
import {
  AcademicGroupStep,
  UniversityAccountStep,
} from "../../src/features/registration/academic/AcademicSteps";
import {
  CompletionView,
  type CompletionState,
  type ConnectionPath,
} from "../../src/features/registration/completion/CompletionView";
import {
  RegistrationFrame,
  type MotionDirection,
} from "../../src/features/registration/ui/RegistrationUi";
import { bindBrowserViewport } from "../../src/platform/browser/viewport";
import "../../src/shared/ui/tokens.css";
import "../../src/shared/ui/base.css";
import "./visual-review.css";

const demoCopy = {
  dataProcessing: "Демо: согласие на обработку тестовых данных",
  accountAccess: "Демо: разрешение доступа к тестовому ЛК",
};
const chatTitle = "Учебная группа • ДЕМО";
type Step = "name" | "group" | "account" | "completion";
type Path = "first" | "later" | "waiting";
type Fault =
  | "none"
  | "name"
  | "group"
  | "account"
  | "open"
  | "check"
  | "expired"
  | "confirm"
  | "waiting"
  | "prepare";
const faults: { value: Fault; label: string }[] = [
  { value: "none", label: "Без ошибки" },
  { value: "name", label: "Сохранение имени" },
  { value: "group", label: "Проверка группы" },
  { value: "account", label: "Сохранение ЛК" },
  { value: "open", label: "Открытие Telegram" },
  { value: "check", label: "Проверка подключения" },
  { value: "expired", label: "Истечение попытки" },
  { value: "confirm", label: "Подтверждение чата" },
  { value: "waiting", label: "Ожидание участника" },
  { value: "prepare", label: "Подготовка приложения" },
];

function Review() {
  const [step, setStep] = useState<Step>("name");
  const [direction, setDirection] = useState<MotionDirection>("forward");
  const [name, setName] = useState("");
  const [group, setGroup] = useState("");
  const [login, setLogin] = useState("");
  const [path, setPath] = useState<Path>("first");
  const [fault, setFault] = useState<Fault>("none");
  const [nameError, setNameError] = useState<string>();
  const [groupError, setGroupError] = useState<"unavailable" | undefined>();
  const [accountError, setAccountError] = useState(false);
  const [completion, setCompletion] = useState<CompletionState>({
    kind: "install",
  });
  const [notice, setNotice] = useState(
    "Используйте вымышленные значения. Все результаты проверки выбираются вручную.",
  );
  const [epoch, setEpoch] = useState(0);
  const [safe, setSafe] = useState(false);
  const [compact, setCompact] = useState(false);
  const fail = (kind: Fault) => {
    if (fault !== kind) return false;
    setFault("none");
    return true;
  };
  const go = (next: Step, back = false) => {
    setDirection(back ? "back" : "forward");
    setStep(next);
  };
  const changeCompletion = (next: CompletionState, back = false) => {
    setDirection(back ? "back" : "forward");
    setCompletion(next);
  };
  const connectionPath: ConnectionPath =
    "path" in completion
      ? completion.path
      : path === "first"
        ? "install"
        : "membership";
  const start = () => {
    setName("");
    setGroup("");
    setLogin("");
    setNameError(undefined);
    setGroupError(undefined);
    setAccountError(false);
    setCompletion({ kind: "install" });
    setFault("none");
    setEpoch((n) => n + 1);
    setNotice(
      "Новый демонстрационный сценарий. Введите только вымышленные данные.",
    );
    go("name", true);
  };
  const prepare = () =>
    changeCompletion({
      kind: "preparing",
      tasks: ["done", "running", "pending", "pending"],
    });
  const kind = step === "completion" ? completion.kind : step;
  const interrupted = kind === "check-error" || kind === "attempt-expired";
  return (
    <div
      className="visual-review"
      data-compact={compact || undefined}
      data-safe={safe || undefined}
    >
      <div className="review-stage" data-review-step={kind}>
        <RegistrationFrame
          composed
          intro
          stepKey={epoch + ":" + kind}
          direction={direction}
          phase={
            step === "name" && epoch === 0 && direction === "forward"
              ? "idle"
              : "enter"
          }
          interrupted={interrupted}
        >
          {step === "name" ? (
            <NameStep
              key={epoch}
              initialName={name}
              onEdit={setName}
              submitting={false}
              error={nameError}
              onSubmit={(value) => {
                setName(value);
                if (fail("name")) {
                  setNameError("Демо: не удалось сохранить имя. Повторите.");
                  return;
                }
                setNameError(undefined);
                go("group");
              }}
            />
          ) : step === "group" ? (
            <AcademicGroupStep
              initialGroup={group}
              onEdit={setGroup}
              submitting={false}
              error={groupError}
              onBack={() => go("name", true)}
              onSubmit={(value) => {
                setGroup(value);
                if (fail("group")) {
                  setGroupError("unavailable");
                  return;
                }
                setGroupError(undefined);
                go("account");
              }}
            />
          ) : step === "account" ? (
            <UniversityAccountStep
              initialLogin={login}
              onEditLogin={setLogin}
              submitting={false}
              error={accountError}
              consentCopy={demoCopy}
              onBack={() => go("group", true)}
              onDetails={(purpose) =>
                setNotice(
                  purpose === "dataProcessing"
                    ? "Демонстрационное согласие на обработку. Юридической силы нет."
                    : "Демонстрационное разрешение доступа. Вызовов к ЛК нет.",
                )
              }
              onSubmit={({ login: value }) => {
                // No password retained, logged or sent; real form clears it on submit.
                setLogin(value);
                if (fail("account")) {
                  setAccountError(true);
                  return;
                }
                setAccountError(false);
                setNotice(
                  "Демо: реквизиты сохранены только в рамках показа; ЛК не подтверждён.",
                );
                changeCompletion(
                  path === "first"
                    ? { kind: "install" }
                    : path === "later"
                      ? { kind: "membership" }
                      : { kind: "waiting-for-participant" },
                );
                go("completion");
              }}
            />
          ) : (
            <CompletionView
              state={completion}
              onOpenTelegram={() => {
                if (fail("open")) {
                  changeCompletion({ kind: "install", openError: true });
                  return;
                }
                changeCompletion({ kind: "install" });
                setNotice(
                  "Демо: внешний Telegram не открывается. Нажмите «Я уже добавил(а) бота».",
                );
              }}
              onCheck={() =>
                changeCompletion({ kind: "checking", path: connectionPath })
              }
              onConfirmChat={() => {
                if (completion.kind !== "confirm-chat") return;
                if (fail("confirm")) {
                  changeCompletion({ ...completion, error: true });
                  return;
                }
                changeCompletion({ kind: "connected", path: "install" });
              }}
              onCancelChat={() => changeCompletion({ kind: "install" }, true)}
              onRestartConnection={() =>
                changeCompletion({ kind: "install" }, true)
              }
              onRefreshConnection={() => {
                if (fail("waiting")) {
                  changeCompletion({
                    kind: "waiting-for-participant",
                    error: true,
                  });
                  return;
                }
                changeCompletion({ kind: "membership" });
              }}
              onContinue={prepare}
              onRetryPreparation={prepare}
              onEnterApp={() =>
                setNotice(
                  "Демонстрация завершена. Рабочее приложение не открывается.",
                )
              }
            />
          )}
        </RegistrationFrame>
      </div>
      <aside className="review-tools" aria-label="Управление демонстрацией">
        <div className="review-label">STUDGROUP / VISUAL DEMO</div>
        <h2>Регистрация V3</h2>
        <p>
          Автономное превью. Не вводите реальные данные. Здесь нет авторизации и
          внешних запросов.
        </p>
        <label className="review-control">
          Сценарий
          <select
            aria-label="Сценарий"
            value={path}
            disabled={step === "completion"}
            onChange={(event) => setPath(event.target.value as Path)}
          >
            <option value="first">Первый участник</option>
            <option value="later">Следующий участник</option>
            <option value="waiting">Другой участник подключает бота</option>
          </select>
        </label>
        <label className="review-control">
          Ошибка при следующем действии
          <select
            aria-label="Ошибка при следующем действии"
            value={fault}
            onChange={(event) => setFault(event.target.value as Fault)}
          >
            {faults.map((item) => (
              <option key={item.value} value={item.value}>
                {item.label}
              </option>
            ))}
          </select>
        </label>
        {step === "completion" && completion.kind === "checking" && (
          <button
            className="review-action"
            onClick={() => {
              if (fail("expired") && completion.path === "install") {
                changeCompletion({ kind: "attempt-expired" });
                return;
              }
              if (fail("check")) {
                changeCompletion({
                  kind: "check-error",
                  path: completion.path,
                  reason:
                    completion.path === "install"
                      ? "permissions"
                      : "not-member",
                });
                return;
              }
              changeCompletion(
                completion.path === "install"
                  ? { kind: "confirm-chat", chatTitle }
                  : { kind: "connected", path: "membership" },
              );
            }}
          >
            Демо: результат проверки
          </button>
        )}
        {step === "completion" &&
          completion.kind === "preparing" &&
          !completion.failed && (
            <button
              className="review-action"
              onClick={() => {
                if (fail("prepare")) {
                  changeCompletion({
                    kind: "preparing",
                    tasks: ["done", "error", "pending", "pending"],
                    failed: true,
                  });
                  return;
                }
                if (completion.tasks.every((task) => task === "done")) {
                  changeCompletion({ kind: "ready" });
                  return;
                }
                changeCompletion({
                  kind: "preparing",
                  tasks: ["done", "done", "done", "done"],
                });
              }}
            >
              {completion.tasks.every((task) => task === "done")
                ? "Демо: подтвердить готовность"
                : "Демо: завершить задачи"}
            </button>
          )}
        <p className="review-notice" aria-live="polite">
          {notice}
        </p>
        <div className="review-options">
          <label>
            <input
              type="checkbox"
              checked={safe}
              onChange={(e) => setSafe(e.target.checked)}
            />{" "}
            Safe area
          </label>
          <label>
            <input
              type="checkbox"
              checked={compact}
              onChange={(e) => setCompact(e.target.checked)}
            />{" "}
            Малый экран
          </label>
        </div>
        <button className="review-reset" onClick={start}>
          Начать заново
        </button>
        <button
          className="review-reset"
          onClick={() => window.location.reload()}
        >
          Повторить вступление
        </button>
      </aside>
    </div>
  );
}

const root = document.getElementById("root");
if (!root) throw new Error("Missing visual demo root");
const dispose = bindBrowserViewport(window, document.documentElement);
window.addEventListener("pagehide", dispose, { once: true });
createRoot(root).render(<Review />);
