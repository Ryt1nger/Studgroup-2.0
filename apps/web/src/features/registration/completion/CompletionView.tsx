import type { ReactNode } from "react";
import { LivingMatter } from "../ui/ParticleSphere";
import {
  ActionRow,
  PrimaryAction,
  RegistrationFrame,
  StepHeading,
  TextAction,
} from "../ui/RegistrationUi";
import { preparationPercent } from "./progress";
import "./completion.css";

// Presentation states only. The common registration controller owns transitions.
// None of these types is a proposed server DTO or evidence of authorization.
export type ConnectionPath = "install" | "membership";
export type PreparationTaskState =
  | "pending"
  | "running"
  | "done"
  | "error"
  | "reused";
export type PreparationTasks = readonly [
  PreparationTaskState,
  PreparationTaskState,
  PreparationTaskState,
  PreparationTaskState,
];

// Named rows are presentation values, not a server DTO. The preparation
// adapter must derive every value from the approved canonical contract.
export type PreparationKey =
  | "lk"
  | "group-schedule"
  | "personal-schedule"
  | "attendance"
  | "performance"
  | "admission";

export type PreparationRows = Readonly<
  Record<PreparationKey, PreparationTaskState>
>;

export type ConnectionErrorReason =
  | "network"
  | "not-found"
  | "permissions"
  | "not-member"
  | "not-admin"
  | "lost"
  | "stale"
  | "conflict"
  | "candidate-invalid";

export type CompletionState =
  | {
      kind: "install";
      saving?: boolean;
      opening?: boolean;
      openError?: boolean;
      synthetic?: boolean;
    }
  | { kind: "membership" }
  | { kind: "checking"; path: ConnectionPath }
  | {
      kind: "check-error";
      path: ConnectionPath;
      reason: ConnectionErrorReason;
      canOpenTelegram?: boolean;
    }
  | {
      kind: "confirm-chat";
      chatTitle: string;
      pending?: "confirm" | "cancel";
      error?: boolean;
    }
  | { kind: "attempt-expired"; restarting?: boolean; error?: boolean }
  | { kind: "waiting-for-participant"; refreshing?: boolean; error?: boolean }
  | { kind: "awaiting-bot"; busy?: boolean }
  | { kind: "recovery"; busy?: boolean; message?: string }
  | {
      kind: "blocked";
      reason: "lk" | "enrollment" | "group" | "consent" | "session";
    }
  | { kind: "connected"; path: ConnectionPath }
  // Four-slot tasks are retained only for the accepted visual preview.
  | { kind: "preparing"; tasks: PreparationTasks; failed?: boolean }
  | {
      kind: "preparing";
      rows: PreparationRows;
      checkingOnly?: boolean;
      telegram?: PreparationTaskState;
      offline?: boolean;
      captchaFailed?: boolean;
      canComplete?: boolean;
      refreshing?: boolean;
      failed?: boolean;
    }
  | { kind: "ready" };

export interface CompletionViewProps {
  state: CompletionState;
  onOpenTelegram: () => void;
  onPrevious?: () => void;
  previousDisabled?: boolean;
  onCheck: () => void;
  onConfirmChat: () => void;
  onCancelChat: () => void;
  onRestartConnection: () => void;
  onRefreshConnection: () => void;
  onContinue: () => void;
  onRetryPreparation: () => void;
  onEnterApp: () => void;
}

const taskLabels = [
  "Подключение к сервисам",
  "Загрузка расписания",
  "Синхронизация данных",
  "Подготовка главного экрана",
] as const;

const taskStatusLabels: Record<PreparationTaskState, string> = {
  pending: "Ожидает",
  running: "В процессе",
  done: "Готово",
  error: "Ошибка",
  reused: "Уже доступно",
};

function Glyph({
  kind,
}: {
  kind: "telegram" | "crown" | "check" | "arrow" | "error";
}) {
  if (kind === "telegram") {
    return (
      <svg viewBox="0 0 24 24" aria-hidden="true">
        <path
          fill="currentColor"
          d="M21.5 3.6 2.8 10.8c-1.3.5-1.3 1.2-.2 1.6l4.8 1.5 1.8 5.6c.2.6.1.8.7.8.5 0 .7-.2 1-.5l2.4-2.3 4.9 3.6c.9.5 1.5.2 1.7-.8l3.2-15.1c.3-1.2-.5-1.9-1.6-1.6ZM8.1 13.6 19 6.7 10.3 15l-.3 3.8-1.9-5.2Z"
        />
      </svg>
    );
  }
  const paths = {
    crown: "m3 7 5 4 4-6 4 6 5-4-2 13H5Z",
    check: "m5 12 4 4L19 6",
    arrow: "M6 18 18 6M8 6h10v10",
    error: "M12 5v8m0 4h.01",
  };
  return (
    <svg viewBox="0 0 24 24" aria-hidden="true">
      <path d={paths[kind]} />
    </svg>
  );
}

function TelegramAction({
  onClick,
  busy,
  synthetic,
}: {
  onClick: () => void;
  busy?: boolean;
  synthetic?: boolean;
}) {
  return (
    <button
      type="button"
      className="reg-primary completion-telegram"
      onClick={onClick}
      disabled={busy}
      aria-label={synthetic ? undefined : "Открыть Telegram"}
      aria-busy={busy || undefined}
    >
      <span>
        {synthetic
          ? busy
            ? "Создаём попытку…"
            : "Начать подключение"
          : busy
            ? "Готовим ссылку…"
            : "Открыть Telegram"}
      </span>
      <Glyph kind="arrow" />
    </button>
  );
}

function Matter({ confirmed = false }: { confirmed?: boolean }) {
  return (
    <div className="completion-matter" aria-hidden="true">
      <LivingMatter />
      {confirmed && (
        <div className="completion-matter-check">
          <Glyph kind="check" />
        </div>
      )}
    </div>
  );
}

// Shared immutable element: polling never rebuilds the sixteen SVG children.
const runningIndicator = (
  <svg viewBox="0 0 24 24">
    {Array.from({ length: 16 }, (_, i) => (
      <circle
        key={i}
        cx="12"
        cy="2"
        r="1.15"
        fill="currentColor"
        opacity={0.2 + i / 19}
        transform={`rotate(${i * 22.5} 12 12)`}
      />
    ))}
  </svg>
);

type Preparing = Extract<CompletionState, { kind: "preparing" }>;

function PreparationPanel({ state }: { state: Preparing }) {
  const ready = "rows" in state && state.canComplete;
  const tasks: PreparationTasks =
    "tasks" in state
      ? state.tasks
      : [
          state.telegram ?? "pending",
          state.rows["group-schedule"],
          state.rows["personal-schedule"],
          ready ? "done" : state.rows.admission,
        ];
  const percent =
    "rows" in state && state.checkingOnly
      ? preparationPercent(["pending", tasks[1], tasks[2], "pending"], false)
      : preparationPercent(tasks, !!ready);
  return (
    <>
      <div className="completion-cloud">
        <div
          role="progressbar"
          aria-label="Подготовка приложения"
          aria-valuenow={percent}
          aria-valuemin={0}
          aria-valuemax={100}
        >
          <LivingMatter percent={percent} />
        </div>
        <h1>{ready ? "Всё готово" : "Подготовка приложения"}</h1>
      </div>
      <ul className="completion-tasks">
        {taskLabels.map((label, index) => {
          const status = tasks[index] ?? "pending";
          return (
            <li key={label}>
              <span
                className={`completion-task-icon completion-task-${status}`}
                aria-hidden="true"
              >
                {(status === "done" || status === "reused") && (
                  <Glyph kind="check" />
                )}
                {status === "running" && runningIndicator}
                {status === "error" && <Glyph kind="error" />}
              </span>
              <span>{label}</span>
              <span className="reg-sr-only"> — {taskStatusLabels[status]}</span>
            </li>
          );
        })}
      </ul>
    </>
  );
}

function InstallInstructions() {
  return (
    <ol className="completion-instructions">
      <li>
        <span className="completion-instruction-icon">
          <Glyph kind="telegram" />
        </span>
        <div>
          <span className="completion-instruction-number">1</span>
          <strong>Добавьте бота в чат вашей группы</strong>
        </div>
      </li>
      <li>
        <span className="completion-instruction-icon">
          <Glyph kind="crown" />
        </span>
        <div>
          <span className="completion-instruction-number">2</span>
          <strong>Сделайте бота администратором чата</strong>
        </div>
      </li>
    </ol>
  );
}

const errorText: Record<ConnectionErrorReason, string> = {
  network: "Не удалось выполнить проверку. Проверьте соединение и повторите.",
  "not-found": "Бот пока не найден в чате вашей группы.",
  permissions: "Боту не хватает прав. Проверьте права администратора в чате.",
  "not-member": "Не удалось подтвердить ваше членство в чате группы.",
  "not-admin": "Подключение должен подтвердить администратор чата.",
  lost: "Восстановите бота в ранее подключённом чате и повторите проверку.",
  stale: "Подтверждение членства устарело. Проверьте его повторно.",
  conflict: "Этот чат нельзя привязать. Проверьте выбранный чат.",
  "candidate-invalid": "Выбор чата больше недействителен. Обновите статус.",
};

const blockedText = {
  lk: "Необходимо подтвердить подключение личного кабинета.",
  enrollment: "Необходимо подтвердить академическую принадлежность.",
  group: "Необходимо подтвердить академическую группу.",
  consent: "Необходимо подтвердить обязательные согласия.",
  session: "Сессия недействительна. Откройте приложение заново.",
};

export function CompletionView({
  state,
  onOpenTelegram,
  onPrevious,
  previousDisabled,
  onCheck,
  onConfirmChat,
  onCancelChat,
  onRestartConnection,
  onRefreshConnection,
  onContinue,
  onRetryPreparation,
  onEnterApp,
}: CompletionViewProps) {
  let body: ReactNode;
  let footer: ReactNode = undefined;
  switch (state.kind) {
    case "install":
      body = (
        <>
          <StepHeading step={4}>
            Подключите бота в Telegram, чтобы получать уведомления
          </StepHeading>
          <InstallInstructions />
          {state.openError && (
            <p className="reg-error" role="alert">
              Не удалось открыть Telegram. Попробуйте ещё раз.
            </p>
          )}
        </>
      );
      footer = (
        <div className="completion-actions">
          <ActionRow onPrevious={onPrevious} disabled={previousDisabled}>
            <TelegramAction
              onClick={onOpenTelegram}
              busy={state.opening}
              synthetic={state.synthetic}
            />
          </ActionRow>
          <TextAction onClick={onCheck}>Я уже добавил(а) бота →</TextAction>
        </div>
      );
      break;
    case "membership":
      body = (
        <div className="completion-centered">
          <StepHeading step={4}>
            Бот уже подключён к вашей академической группе
          </StepHeading>
          <p>Повторно добавлять бота не нужно. Подтвердите членство в чате.</p>
        </div>
      );
      footer = (
        <ActionRow onPrevious={onPrevious} disabled={previousDisabled}>
          <PrimaryAction onClick={onCheck}>Проверить членство</PrimaryAction>
        </ActionRow>
      );
      break;
    case "checking":
      body = (
        <div className="completion-centered" role="status" aria-busy="true">
          <StepHeading step={4}>
            {state.path === "install"
              ? "Проверяем добавление бота"
              : "Проверяем ваше членство в чате"}
          </StepHeading>
          <Matter />
          <p>Проверка…</p>
        </div>
      );
      break;
    case "check-error":
      body = (
        <div className="completion-centered">
          <StepHeading step={4}>Не удалось подтвердить подключение</StepHeading>
          <p role="alert">{errorText[state.reason]}</p>
        </div>
      );
      footer = (
        <div className="completion-actions">
          <PrimaryAction onClick={onCheck}>Повторить проверку</PrimaryAction>
          {state.path === "install" && state.canOpenTelegram !== false && (
            <TextAction onClick={onOpenTelegram}>Открыть Telegram</TextAction>
          )}
        </div>
      );
      break;
    case "confirm-chat": {
      const title = state.chatTitle.trim();
      const busy = state.pending !== undefined;
      const displayTitle = title || "Название чата недоступно";
      body = (
        <>
          <StepHeading step={4}>
            Подтвердите выбранный чат вашей академической группы
          </StepHeading>
          <div className="completion-chat">
            <span className="completion-instruction-icon">
              <Glyph kind="telegram" />
            </span>
            <div className="completion-chat-info">
              <span>Выбранный чат</span>
              <strong dir="auto">{displayTitle}</strong>
            </div>
          </div>
          <p className="completion-note">
            Убедитесь, что это общий чат вашей группы.
          </p>
          {!title && (
            <p className="reg-error" role="alert">
              Не удалось получить название. Отмените выбор и попробуйте снова.
            </p>
          )}
          {state.error && !busy && title && (
            <p className="reg-error" role="alert">
              Не удалось выполнить действие. Повторите попытку.
            </p>
          )}
        </>
      );
      footer = (
        <div className="completion-actions">
          <PrimaryAction
            onClick={onConfirmChat}
            disabled={!title || busy}
            busy={state.pending === "confirm"}
          >
            {state.pending === "confirm" ? "Подтверждаем…" : "Подтвердить чат"}
          </PrimaryAction>
          <button
            type="button"
            className="reg-text-action"
            disabled={busy}
            aria-busy={state.pending === "cancel" || undefined}
            onClick={onCancelChat}
          >
            {state.pending === "cancel" ? "Отменяем…" : "Отменить выбор"}
          </button>
        </div>
      );
      break;
    }
    case "attempt-expired":
      body = (
        <div className="completion-centered">
          <StepHeading step={4}>Время подключения истекло</StepHeading>
          <p role="status">
            Начните новую попытку, чтобы безопасно подключить чат группы.
          </p>
          {state.error && (
            <p role="alert">Не удалось начать попытку. Повторите действие.</p>
          )}
        </div>
      );
      footer = (
        <PrimaryAction onClick={onRestartConnection} busy={state.restarting}>
          {state.restarting ? "Начинаем…" : "Начать заново"}
        </PrimaryAction>
      );
      break;
    case "waiting-for-participant":
      body = (
        <div className="completion-centered" role="status">
          <StepHeading step={4}>Подключение уже начато</StepHeading>
          <Matter />
          <p>
            Дождитесь подключения бота уполномоченным участником вашей группы.
            Добавлять бота повторно не нужно.
          </p>
          {state.error && (
            <p role="alert">Не удалось обновить статус. Попробуйте снова.</p>
          )}
        </div>
      );
      footer = (
        <PrimaryAction onClick={onRefreshConnection} busy={state.refreshing}>
          {state.refreshing ? "Проверяем…" : "Проверить статус"}
        </PrimaryAction>
      );
      break;
    case "awaiting-bot":
      body = (
        <>
          <StepHeading step={4}>Подключите бота к чату группы</StepHeading>
          <InstallInstructions />
        </>
      );
      footer = (
        <div className="completion-actions">
          <PrimaryAction onClick={onRefreshConnection} busy={state.busy}>
            Проверить статус
          </PrimaryAction>
          <button
            type="button"
            className="reg-text-action"
            disabled={state.busy}
            onClick={onCancelChat}
          >
            Выбрать другой чат
          </button>
        </div>
      );
      break;
    case "recovery":
      body = (
        <div className="completion-centered" role="status">
          <StepHeading step={4}>Уточняем статус подключения</StepHeading>
          <Matter />
          <p>
            {state.message ??
              "Дождитесь проверки результата. Не подключайте новый чат."}
          </p>
        </div>
      );
      footer = (
        <PrimaryAction onClick={onCheck} busy={state.busy}>
          Проверить статус
        </PrimaryAction>
      );
      break;
    case "blocked":
      body = (
        <div className="completion-centered">
          <StepHeading step={4}>Регистрация не завершена</StepHeading>
          <p role="alert">{blockedText[state.reason]}</p>
        </div>
      );
      if (state.reason !== "session") {
        footer = (
          <PrimaryAction onClick={onRefreshConnection}>
            Проверить регистрацию
          </PrimaryAction>
        );
      }
      break;
    case "connected":
      body = (
        <div className="completion-centered" role="status">
          <Matter confirmed />
          <h1>
            {state.path === "install"
              ? "Бот добавлен"
              : "Членство подтверждено"}
          </h1>
          <p>
            {state.path === "install"
              ? "Подключение чата и ваше членство подтверждены"
              : "Вы состоите в подключённом чате вашей группы"}
          </p>
        </div>
      );
      footer = <PrimaryAction onClick={onContinue}>Продолжить</PrimaryAction>;
      break;
    case "preparing":
      body = (
        <div className="completion-preparation">
          <div
            role="status"
            aria-busy={!state.failed && !("rows" in state && state.canComplete)}
          >
            <PreparationPanel state={state} />
          </div>
          {"rows" in state && state.offline && (
            <p role="status">Восстанавливаем соединение…</p>
          )}
          {state.failed && (
            <div className="reg-error" role="alert">
              {"rows" in state && state.captchaFailed
                ? "Не удалось завершить проверку CAPTCHA на сайте РАНХиГС. Дождитесь повторной проверки."
                : "Не удалось завершить подготовку приложения."}
              {"rows" in state && onPrevious && (
                <TextAction onClick={onRetryPreparation}>
                  Повторить проверку
                </TextAction>
              )}
            </div>
          )}
        </div>
      );
      if ("rows" in state && onPrevious) {
        const ready =
          state.canComplete === true && !state.failed && !state.offline;
        footer = (
          <PrimaryAction
            back={!ready}
            onClick={ready ? onContinue : onPrevious}
            busy={ready && state.refreshing}
          >
            {ready ? "Войти в приложение" : "Назад"}
          </PrimaryAction>
        );
      } else if (state.failed) {
        footer = (
          <PrimaryAction onClick={onRetryPreparation}>
            Повторить подготовку
          </PrimaryAction>
        );
      } else if ("rows" in state) {
        footer = (
          <PrimaryAction
            onClick={onContinue}
            disabled={!state.canComplete}
            busy={state.refreshing}
          >
            Войти в приложение
          </PrimaryAction>
        );
      }
      break;
    case "ready":
      body = (
        <div className="completion-centered" role="status">
          <div className="completion-cloud">
            <LivingMatter percent={100} />
          </div>
          <h1>Всё готово</h1>
          <p>Регистрация завершена. Добро пожаловать в StudGroup.</p>
        </div>
      );
      footer = (
        <PrimaryAction onClick={onEnterApp}>Войти в приложение</PrimaryAction>
      );
      break;
  }

  // Compatible with the pinned baseline and Agent 01's published frame
  // interface. The old frame ignores these optional presentation props.
  const motion = {
    intro: false,
    stepKey: state.kind,
    direction: "forward" as const,
    interrupted:
      state.kind === "check-error" ||
      state.kind === "attempt-expired" ||
      state.kind === "blocked",
  };
  return (
    <RegistrationFrame {...motion} footer={footer}>
      <section key={state.kind} className="completion-content">
        {body}
      </section>
    </RegistrationFrame>
  );
}
