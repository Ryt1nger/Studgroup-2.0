// Explicit local-only visual review. Not a controller, auth or API adapter.
import { useState } from "react";
import { createRoot } from "react-dom/client";
import { NameStep } from "../../src/features/registration/NameStep";
import type { RegistrationState } from "../../src/features/registration/api";
import type {
  ConsentDocuments,
  UniversityAccount,
} from "../../src/features/registration/academic/universityAccountApi";
import type { AcademicIssue } from "../../src/features/registration/academic/integration";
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

const documents: ConsentDocuments = {
  documents: [
    {
      purpose: "university_account_storage",
      version: "demo-only",
      document_sha256: "a".repeat(64),
      text: "Демо: согласие на обработку тестовых данных",
      synthetic: true,
    },
    {
      purpose: "university_account_access",
      version: "demo-only",
      document_sha256: "b".repeat(64),
      text: "Демо: разрешение доступа к тестовому ЛК",
      synthetic: true,
    },
  ],
};
const account: UniversityAccount = {
  revision: 0,
  credentials_status: "not_saved",
  verification_status: "not_verified",
  storage_consent_status: "required",
  access_consent_status: "required",
};
const catalog = { institutions: [{ id: "ranepa", name: "РАНХиГС" }] };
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
  const [path, setPath] = useState<Path>("first");
  const [fault, setFault] = useState<Fault>("none");
  const [nameError, setNameError] = useState<string>();
  const [groupError, setGroupError] = useState<AcademicIssue>();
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
  const registration: RegistrationState = {
    user_id: "00000000-0000-4000-8000-000000000001",
    registration_session_id: "00000000-0000-4000-8000-000000000002",
    display_name: name || "Демо",
    next_step: step === "account" ? "university_account" : "academic_group",
    academic_group:
      step === "account"
        ? {
            id: "00000000-0000-4000-8000-000000000003",
            institution_id: "ranepa",
            group_code: group,
          }
        : null,
    registration_complete: false,
    access_scope: "registration",
    session_expires_at: new Date(Date.now() + 3600000).toISOString(),
  };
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
              registration={registration}
              catalog={catalog}
              initialGroup={group}
              onEdit={setGroup}
              submitting={false}
              issue={groupError}
              onResolve={() => setGroupError(undefined)}
              onContinueSaved={() => go("account")}
              onBack={() => go("name", true)}
              onSubmit={(value) => {
                setGroup(value.group_code);
                if (fail("group")) {
                  setGroupError({
                    message: "Демо: не удалось проверить группу.",
                    action: "edit",
                    field: "group",
                  });
                  return;
                }
                setGroupError(undefined);
                go("account");
              }}
            />
          ) : step === "account" ? (
            <UniversityAccountStep
              registration={registration}
              account={account}
              documents={documents}
              submitting={false}
              issue={
                accountError
                  ? {
                      message:
                        "Демо: не удалось сохранить данные. Введите пароль ещё раз.",
                      action: "edit",
                    }
                  : undefined
              }
              onResolve={() => setAccountError(false)}
              onContinueSaved={() => go("completion")}
              onRemove={() => setNotice("Демо: реквизиты отсутствуют.")}
              onBack={() => go("group", true)}
              onSubmit={() => {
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
                if (
                  "tasks" in completion &&
                  completion.tasks.every((task) => task === "done")
                ) {
                  changeCompletion({ kind: "ready" });
                  return;
                }
                changeCompletion({
                  kind: "preparing",
                  tasks: ["done", "done", "done", "done"],
                });
              }}
            >
              {"tasks" in completion &&
              completion.tasks.every((task) => task === "done")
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
