import type { ReactNode } from "react";
import { LivingMatter } from "../ui/LivingMatter";
import {
  PrimaryAction,
  RegistrationFrame,
  StepHeading,
  TextAction,
} from "../ui/RegistrationUi";
import "./completion.css";

// Presentation states only. The future controller owns every state transition.
// None of these types is a proposed server DTO or evidence of authorization.
export type ConnectionPath = "install" | "membership";
export type PreparationTaskState = "pending" | "running" | "done" | "error";
export type PreparationTasks = readonly [
  PreparationTaskState,
  PreparationTaskState,
  PreparationTaskState,
  PreparationTaskState,
];

export type CompletionState =
  | { kind: "install"; opening?: boolean; openError?: boolean }
  | { kind: "membership" }
  | { kind: "checking"; path: ConnectionPath }
  | {
      kind: "check-error";
      path: ConnectionPath;
      reason: "network" | "not-found" | "permissions" | "not-member";
    }
  | {
      kind: "confirm-chat";
      chatTitle: string;
      pending?: "confirm" | "cancel";
      error?: boolean;
    }
  | { kind: "attempt-expired"; restarting?: boolean; error?: boolean }
  | { kind: "waiting-for-participant"; refreshing?: boolean; error?: boolean }
  | { kind: "connected"; path: ConnectionPath }
  | { kind: "preparing"; tasks: PreparationTasks; failed?: boolean }
  | { kind: "ready" };

export interface CompletionViewProps {
  state: CompletionState;
  onOpenTelegram: () => void;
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
}: {
  onClick: () => void;
  busy?: boolean;
}) {
  return (
    <button
      type="button"
      className="reg-primary completion-telegram"
      onClick={onClick}
      disabled={busy}
      aria-busy={busy || undefined}
    >
      <span>{busy ? "Открываем Telegram…" : "Открыть Telegram"}</span>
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

function PreparationRing({ ready }: { ready: boolean }) {
  return (
    <div className="completion-ring" aria-hidden="true">
      <svg viewBox="0 0 200 200">
        {Array.from({ length: 68 }, (_, index) => (
          <line
            key={index}
            x1="100"
            y1="8"
            x2="100"
            y2="19"
            transform={`rotate(${(index * 360) / 68} 100 100)`}
            className={ready ? "completion-tick-done" : "completion-tick"}
          />
        ))}
      </svg>
      <div className="completion-ring-center">
        {ready ? <Glyph kind="check" /> : <span>…</span>}
        <small>{ready ? "Готово" : "Подготовка приложения"}</small>
      </div>
    </div>
  );
}

function PreparationList({ tasks }: { tasks: PreparationTasks }) {
  return (
    <ul className="completion-tasks">
      {taskLabels.map((label, index) => {
        const status = tasks[index] ?? "pending";
        return (
          <li key={label}>
            <span
              className={`completion-task-icon completion-task-${status}`}
              aria-hidden="true"
            >
              {status === "done" && <Glyph kind="check" />}
              {status === "error" && <Glyph kind="error" />}
            </span>
            <span>{label}</span>
            <span className="reg-sr-only"> — {taskStatusLabels[status]}</span>
          </li>
        );
      })}
    </ul>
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

const errorText = {
  network: "Не удалось выполнить проверку. Проверьте соединение и повторите.",
  "not-found": "Бот пока не найден в чате вашей группы.",
  permissions: "Боту не хватает прав. Проверьте права администратора в чате.",
  "not-member": "Не удалось подтвердить ваше членство в чате группы.",
};

export function CompletionView({
  state,
  onOpenTelegram,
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
          <TelegramAction onClick={onOpenTelegram} busy={state.opening} />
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
        <PrimaryAction onClick={onCheck}>Проверить членство</PrimaryAction>
      );
      break;
    case "checking":
      body = (
        <div className="completion-centered" role="status" aria-busy="true">
          <StepHeading step={5}>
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
          <StepHeading step={5}>Не удалось подтвердить подключение</StepHeading>
          <p role="alert">{errorText[state.reason]}</p>
        </div>
      );
      footer = (
        <div className="completion-actions">
          <PrimaryAction onClick={onCheck}>Повторить проверку</PrimaryAction>
          {state.path === "install" && (
            <TextAction onClick={onOpenTelegram}>Открыть Telegram</TextAction>
          )}
        </div>
      );
      break;
    case "confirm-chat": {
      const title = state.chatTitle.trim();
      const busy = state.pending !== undefined;
      body = (
        <>
          <StepHeading step={5}>
            Подтвердите выбранный чат вашей академической группы
          </StepHeading>
          <div className="completion-chat">
            <span className="completion-instruction-icon">
              <Glyph kind="telegram" />
            </span>
            <div className="completion-chat-info">
              <span>Выбранный чат</span>
              <strong>
                <bdi>{title || "Название чата недоступно"}</bdi>
              </strong>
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
            {state.pending === "confirm"
              ? "Подтверждаем…"
              : "Подтвердить чат"}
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
          <StepHeading step={5}>Время подключения истекло</StepHeading>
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
            Другой участник вашей группы подключает бота. Дождитесь окончания
            подключения — добавлять бота повторно не нужно.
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
              ? "Теперь вы будете получать уведомления в Telegram"
              : "Вы состоите в подключённом чате вашей группы"}
          </p>
        </div>
      );
      footer = <PrimaryAction onClick={onContinue}>Продолжить</PrimaryAction>;
      break;
    case "preparing":
      body = (
        <div className="completion-preparation">
          <div role="status" aria-busy={!state.failed}>
            <PreparationRing ready={false} />
            <h1 className="reg-sr-only">Подготовка приложения</h1>
            <PreparationList tasks={state.tasks} />
          </div>
          {state.failed && (
            <p className="reg-error" role="alert">
              Не удалось завершить подготовку приложения.
            </p>
          )}
        </div>
      );
      if (state.failed) {
        footer = (
          <PrimaryAction onClick={onRetryPreparation}>
            Повторить подготовку
          </PrimaryAction>
        );
      }
      break;
    case "ready":
      body = (
        <div className="completion-centered" role="status">
          <PreparationRing ready />
          <h1>Всё готово</h1>
          <p>Регистрация завершена. Добро пожаловать в StudGroup.</p>
        </div>
      );
      footer = (
        <PrimaryAction onClick={onEnterApp}>Открыть приложение</PrimaryAction>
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
      state.kind === "check-error" || state.kind === "attempt-expired",
  };
  return (
    <RegistrationFrame {...motion} footer={footer}>
      <section key={state.kind} className="completion-content reg-enter">
        {body}
      </section>
    </RegistrationFrame>
  );
}
