import { useEffect, useRef, useState } from "react";
import type { Platform } from "../../platform/types";
import { createApiClient } from "../../shared/api/client";
import { getApiBase } from "../../shared/config/env";
import { createRegistrationApi } from "./api";
import { createAcademicGroupApi } from "./academic/api";
import { createUniversityAccountApi } from "./academic/universityAccountApi";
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
  StepHeading,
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
        academic: createAcademicGroupApi(client),
        account: createUniversityAccountApi(client),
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
    window.addEventListener("online", resume);
    window.addEventListener("focus", resume);
    window.addEventListener("pageshow", resume);
    document.addEventListener("visibilitychange", resume);
    return () => {
      alive = false;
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
          key={view.contextKey}
          institutionName={view.institution.name}
          initialGroup={view.initialGroup}
          submitting={view.submitting}
          error={view.error}
          onEdit={(group) => controller.current?.editGroup(group)}
          onSubmit={(group) => void controller.current?.saveGroup(group)}
          onLogout={logout}
          onFeedback={feedback}
        />
      );
      break;
    case "account": {
      const storage = view.documents.documents.find(
        (doc) => doc.purpose === "university_account_storage",
      );
      const access = view.documents.documents.find(
        (doc) => doc.purpose === "university_account_access",
      );
      screen =
        storage && access ? (
          <UniversityAccountStep
            key={view.contextKey}
            consentCopy={{
              dataProcessing: storage.text + " (" + storage.version + ")",
              accountAccess: access.text + " (" + access.version + ")",
            }}
            submitting={view.submitting}
            error={view.error}
            onSubmit={(input) => void controller.current?.saveAccount(input)}
            onLogout={logout}
            onFeedback={feedback}
          />
        ) : (
          <RegistrationFrame>
            <RegistrationStatus kind="error">
              Документы согласия недоступны.
            </RegistrationStatus>
            <TextAction onClick={retry}>Повторить</TextAction>
          </RegistrationFrame>
        );
      break;
    }
    case "connection-pending":
      // Published server state permits registration scope only. The accepted
      // completion adapter and finalization contract must arrive separately.
      screen = (
        <RegistrationFrame
          footer={
            <>
              <PrimaryAction onClick={retry}>Обновить состояние</PrimaryAction>
              <TextAction onClick={logout}>Выйти</TextAction>
            </>
          }
        >
          <StepHeading step={4}>Подключение академической группы</StepHeading>
          <p>Группа: {view.groupCode}</p>
          <p>
            {view.account.credentials_status === "saved"
              ? "Реквизиты сохранены."
              : "Реквизиты не сохранены."}{" "}
            {view.account.verification_status === "verified"
              ? "Проверка ЛК подтверждена сервером."
              : "ЛК не подтверждён."}
          </p>
          <p role="status">
            Подключение чата пока недоступно в этой сборке. Регистрация не
            завершена.
          </p>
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
      stepKey={view.kind}
      phase={view.kind === "loading" ? "idle" : "enter"}
      interrupted={view.kind === "auth-error"}
    >
      {screen}
    </RegistrationFrame>
  );
}
