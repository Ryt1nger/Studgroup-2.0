import { useEffect, useRef, useState } from "react";
import type { Platform } from "../../platform/types";
import { createApiClient } from "../../shared/api/client";
import { getApiBase } from "../../shared/config/env";
import { createRegistrationApi } from "./api";
import {
  createRegistrationController,
  type RegistrationView,
} from "./controller";
import { IdentityView } from "./IdentityView";
import {
  RegistrationFrame,
  RegistrationStatus,
  PrimaryAction,
} from "./ui/RegistrationUi";

// Real-user processing is NOT approved. This gate is compiled out of production
// and cannot be enabled through query parameters or browser storage.
const syntheticOnly = () =>
  import.meta.env.MODE === "registration-test" &&
  window.location.origin === "https://studgroup.test:8443";

export function RegistrationApp({ platform }: { platform: Platform }) {
  const [view, setView] = useState<RegistrationView>({ kind: "loading" });
  const controller = useRef<ReturnType<
    typeof createRegistrationController
  > | null>(null);
  useEffect(() => {
    let alive = true;
    if (!syntheticOnly()) {
      setView({
        kind: "auth-error",
        message: "Регистрация пока недоступна.",
        retryable: false,
      });
      return;
    }
    const instance = createRegistrationController(
      createRegistrationApi(createApiClient(getApiBase())),
      setView,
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
  if (view.kind === "consent") {
    return (
      <RegistrationFrame
        footer={
          <PrimaryAction
            onClick={() => {
              if (!syntheticOnly()) return;
              const proof = platform.getLaunchProof();
              if (proof) void controller.current?.authenticate(proof);
              else
                setView({
                  kind: "auth-error",
                  message: "Нет данных запуска. Откройте приложение заново.",
                  retryable: false,
                });
            }}
          >
            Согласен на тест
          </PrimaryAction>
        }
      >
        <RegistrationStatus kind="success">
          Тестовое согласие. Используются только синтетические данные. Не
          вводите реальные персональные данные.
        </RegistrationStatus>
      </RegistrationFrame>
    );
  }
  return (
    <IdentityView
      state={view}
      onSubmit={(name) => void controller.current?.save(name)}
      onEdit={(name) => controller.current?.editName(name)}
      onRetry={() => void controller.current?.retry()}
      onLogout={() => void controller.current?.logout()}
      onFeedback={() => platform.hapticFeedback?.()}
    />
  );
}
