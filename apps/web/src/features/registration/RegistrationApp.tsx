import { useEffect, useRef, useState } from "react";
import type { Platform } from "../../platform/types";
import { createApiClient } from "../../shared/api/client";
import { getApiBase } from "../../shared/config/env";
import { createRegistrationApi } from "./api";
import { createAcademicIntegration } from "./academic/integration";
import { CompletionView } from "./completion/CompletionView";
import {
  AcademicGroupStep,
  UniversityAccountStep,
} from "./academic/AcademicSteps";
import {
  createRegistrationController,
  type RegistrationView,
} from "./controller";
import { IdentityView } from "./IdentityView";
import {
  RegistrationFrame,
  RegistrationStatus,
  PrimaryAction,
  TextAction,
} from "./ui/RegistrationUi";

// Real-user processing is NOT approved. This gate is compiled out of production
// and cannot be enabled through query parameters or browser storage.
const syntheticOnly = () =>
  import.meta.env.MODE === "registration-test" &&
  window.location.origin === "https://studgroup.test:8443";

export function RegistrationApp({ platform }: { platform: Platform }) {
  const [snapshot, setSnapshot] = useState<{
    owner: Platform;
    view: RegistrationView;
  }>({ owner: platform, view: { kind: "loading" } });
  const view: RegistrationView =
    snapshot.owner === platform ? snapshot.view : { kind: "loading" };
  const controller = useRef<ReturnType<
    typeof createRegistrationController
  > | null>(null);
  useEffect(() => {
    let alive = true;
    const setView = (next: RegistrationView) => {
      if (alive) setSnapshot({ owner: platform, view: next });
    };
    if (!syntheticOnly()) {
      setView({
        kind: "auth-error",
        message: "Регистрация пока недоступна.",
        retryable: false,
      });
      return;
    }
    const client = createApiClient(getApiBase());
    const instance = createRegistrationController(
      createRegistrationApi(client),
      setView,
      {
        academic: createAcademicIntegration(client),
        client,
      },
    );
    controller.current = instance;
    void platform.ready.then((ready) => {
      if (!alive) return;
      setView(
        ready === "ready" && platform.kind === "telegram"
          ? { kind: "consent" }
          : {
              kind: "auth-error",
              message: "Откройте приложение в Telegram.",
              retryable: false,
            },
      );
    });
    const resume = () => {
      if (!document.hidden) void instance.resume();
    };
    const poll = window.setInterval(() => {
      if (!document.hidden) void instance.poll();
    }, 5000);
    window.addEventListener("online", resume);
    window.addEventListener("focus", resume);
    window.addEventListener("pageshow", resume);
    document.addEventListener("visibilitychange", resume);
    return () => {
      alive = false;
      window.clearInterval(poll);
      instance.dispose();
      controller.current = null;
      window.removeEventListener("online", resume);
      window.removeEventListener("focus", resume);
      window.removeEventListener("pageshow", resume);
      document.removeEventListener("visibilitychange", resume);
    };
  }, [platform]);
  const logout = () => void controller.current?.logout();
  const retry = () => void controller.current?.retry();
  const feedback = () => platform.hapticFeedback?.();
  let screen;
  switch (view.kind) {
    case "consent":
      screen = (
        <RegistrationFrame
          footer={
            <PrimaryAction
              onClick={() => {
                if (!syntheticOnly()) return;
                const proof = platform.getLaunchProof();
                if (proof) void controller.current?.authenticate(proof);
                else
                  setSnapshot({
                    owner: platform,
                    view: {
                      kind: "auth-error",
                      message:
                        "Нет данных запуска. Откройте приложение заново.",
                      retryable: false,
                    },
                  });
              }}
            >
              Согласен на тест
            </PrimaryAction>
          }
        >
          <div className="reg-heading">
            <h1>Тестовая регистрация</h1>
            <p>
              Используются только синтетические данные. Не вводите реальные
              персональные данные.
            </p>
          </div>
        </RegistrationFrame>
      );
      break;
    case "group":
      screen = (
        <AcademicGroupStep
          registration={view.registration}
          contextKey={view.contextKey}
          catalog={view.catalog}
          initialGroup={view.initialGroup}
          submitting={view.submitting}
          issue={view.issue}
          onEdit={(group) => controller.current?.editGroup(group)}
          onSubmit={(input) => void controller.current?.saveGroup(input)}
          onBack={logout}
          backLabel="Выйти"
          onResolve={(action) => void controller.current?.resolve(action)}
          onContinueSaved={retry}
          onFeedback={feedback}
        />
      );
      break;
    case "account":
      screen = (
        <UniversityAccountStep
          registration={view.registration}
          contextKey={view.contextKey}
          documents={view.documents}
          account={view.account}
          submitting={view.submitting}
          issue={view.issue}
          onSubmit={(input) => void controller.current?.saveAccount(input)}
          onRemove={() => void controller.current?.removeAccount()}
          onBack={logout}
          backLabel="Выйти"
          onResolve={(action) => void controller.current?.resolve(action)}
          onContinueSaved={retry}
          onFeedback={feedback}
        />
      );
      break;
    case "completion":
      screen = (
        <CompletionView
          state={view.state}
          onOpenTelegram={() =>
            void controller.current?.connectionIntent("open")
          }
          onCheck={() => void controller.current?.connectionIntent("check")}
          onConfirmChat={() =>
            void controller.current?.connectionIntent("confirm")
          }
          onCancelChat={() =>
            void controller.current?.connectionIntent("cancel")
          }
          onRestartConnection={() =>
            void controller.current?.connectionIntent("restart")
          }
          onRefreshConnection={() =>
            void controller.current?.connectionIntent("refresh")
          }
          onContinue={() => void controller.current?.continueCompletion()}
          onRetryPreparation={retry}
          onEnterApp={() => void controller.current?.enterApp()}
        />
      );
      break;
    case "home":
      screen = (
        <RegistrationFrame
          footer={<PrimaryAction onClick={logout}>Выйти</PrimaryAction>}
        >
          <div className="reg-heading">
            <h1>Главная</h1>
            <p>StudGroup</p>
            <p>Тестовая регистрация завершена. Доступ подтверждён сервером.</p>
            <p>Учебные данные и реальные сборщики пока не подключены.</p>
          </div>
          <TextAction onClick={retry}>Проверить доступ</TextAction>
        </RegistrationFrame>
      );
      break;
    default:
      screen = (
        <IdentityView
          state={view}
          onSubmit={(name) => void controller.current?.save(name)}
          onEdit={(name) => controller.current?.editName(name)}
          onRetry={retry}
          onLogout={logout}
          onFeedback={feedback}
        />
      );
  }
  return (
    <RegistrationFrame
      composed
      intro
      stepKey={view.kind === "completion" ? view.state.kind : view.kind}
      phase={view.kind === "loading" ? "idle" : "enter"}
      interrupted={view.kind === "auth-error"}
    >
      {screen}
    </RegistrationFrame>
  );
}
