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
  PrimaryAction,
  TextAction,
} from "./ui/RegistrationUi";

// The two test builds are distinct. The real identity pilot cannot accept
// LK credentials; both modes are compiled out of the production build.
const syntheticOnly = () =>
  import.meta.env.MODE === "registration-test" &&
  window.location.origin === "https://studgroup.test:8443";
const pilotOnly = () =>
  import.meta.env.MODE === "registration-pilot" &&
  window.location.origin === "https://studgroup-2-staging.onrender.com";

type AppView = RegistrationView | { kind: "launching" };

export function RegistrationApp({ platform }: { platform: Platform }) {
  const [snapshot, setSnapshot] = useState<{
    owner: Platform;
    view: AppView;
  }>({ owner: platform, view: { kind: "launching" } });
  const view: AppView =
    snapshot.owner === platform ? snapshot.view : { kind: "launching" };
  const controller = useRef<ReturnType<
    typeof createRegistrationController
  > | null>(null);
  useEffect(() => {
    let alive = true;
    const setView = (next: RegistrationView) => {
      if (alive) setSnapshot({ owner: platform, view: next });
    };
    if (!syntheticOnly() && !pilotOnly()) {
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
        pilot: pilotOnly(),
      },
    );
    controller.current = instance;
    void platform.ready.then((ready) => {
      if (!alive) return;
      setView(
        ready === "ready" &&
          platform.kind === "telegram" &&
          platform.getLaunchProof()
          ? { kind: "consent" }
          : {
              kind: "auth-error",
              message:
                "Не удалось получить данные запуска Telegram. Закройте приложение и откройте его заново.",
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
    case "launching":
      screen = (
        <RegistrationFrame>
          <span className="reg-sr-only" role="status">
            Подключение к Telegram…
          </span>
        </RegistrationFrame>
      );
      break;
    case "consent":
      screen = (
        <RegistrationFrame
          footer={
            <PrimaryAction
              onClick={() => {
                if (!syntheticOnly() && !pilotOnly()) return;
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
              {pilotOnly() ? "Согласен на закрытый тест" : "Согласен на тест"}
            </PrimaryAction>
          }
        >
          <div className="reg-heading">
            <h1>
              {pilotOnly() ? "Закрытое тестирование" : "Тестовая регистрация"}
            </h1>
            {pilotOnly() ? (
              <p>
                Разрешаю сохранить мой Telegram ID, имя и код группы в отдельной
                тестовой среде StudGroup для проверки входа и восстановления
                регистрации. Реквизиты ЛК на этом этапе не запрашиваются.
              </p>
            ) : (
              <p>
                Используются только синтетические данные. Не вводите реальные
                персональные данные.
              </p>
            )}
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
    case "pilot-lk-pending":
      screen = (
        <RegistrationFrame
          footer={<PrimaryAction onClick={logout}>Выйти</PrimaryAction>}
        >
          <div className="reg-heading">
            <h1>Группа сохранена</h1>
            <p>
              Вход через Telegram и выбор группы подтверждены сервером.
              Подключение ЛК пока закрыто. Регистрация не завершена.
            </p>
          </div>
          <TextAction onClick={retry}>Проверить состояние</TextAction>
        </RegistrationFrame>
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
      phase={
        view.kind === "launching" || view.kind === "loading" ? "idle" : "enter"
      }
      interrupted={view.kind === "auth-error"}
    >
      {screen}
    </RegistrationFrame>
  );
}
