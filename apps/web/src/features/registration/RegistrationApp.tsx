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
import { RegistrationFrame, PrimaryAction } from "./ui/RegistrationUi";

const syntheticOnly = () =>
  import.meta.env.MODE === "registration-test" &&
  window.location.origin === "https://studgroup.test:8443";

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
    let pollingPreparation = false;
    const setView = (next: RegistrationView) => {
      const waiting =
        next.kind === "completion" &&
        (next.state.kind === "awaiting-bot" ||
          (next.state.kind === "preparing" &&
            "rows" in next.state &&
            !next.state.canComplete &&
            !next.state.failed));
      if (waiting && !pollingPreparation) {
        delay = 3000;
        schedule();
      }
      pollingPreparation = waiting;
      if (!alive) return;
      // The controller can prepare a dependent draft early. Keep the actual
      // submitted form on screen until the previous mutation is acknowledged.
      setSnapshot((previous) => {
        const old = previous.view;
        if (
          previous.owner === platform &&
          ((old.kind === "name" &&
            next.kind === "group" &&
            next.pendingPrevious) ||
            (old.kind === "group" &&
              next.kind === "account" &&
              next.pendingPrevious) ||
            (old.kind === "account" &&
              next.kind === "completion" &&
              next.state.kind === "install" &&
              next.state.saving))
        )
          return { owner: platform, view: { ...old, submitting: true } };
        return { owner: platform, view: next };
      });
    };
    if (!syntheticOnly() && import.meta.env.MODE !== "production") {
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
        academic: createAcademicIntegration(
          client,
          undefined,
          !syntheticOnly(),
        ),
        client,
        clientLaunch: !syntheticOnly(),
        openLink: (url) => {
          if (!alive) return;
          if (platform.openTelegramLink) platform.openTelegramLink(url);
          else window.location.assign(url);
        },
      },
    );
    controller.current = instance;
    const unavailable = () =>
      setView({
        kind: "auth-error",
        message: "Ошибка. Перезапустите приложение.",
        retryable: false,
      });
    void platform.ready
      .then((ready) => {
        if (!alive) return;
        const proof =
          ready === "ready" &&
          platform.kind === "telegram" &&
          platform.getLaunchProof();
        if (!proof) return unavailable();
        if (syntheticOnly()) setView({ kind: "consent" });
        else void instance.authenticate(proof);
      })
      .catch(unavailable);
    let timer: number | undefined;
    let delay = 4000;
    const schedule = () => {
      window.clearTimeout(timer);
      if (!alive || document.hidden) return;
      timer = window.setTimeout(async () => {
        if (!alive || document.hidden) return;
        try {
          await instance.poll();
          delay = Math.min(pollingPreparation ? 6000 : 30000, delay * 1.5);
        } finally {
          schedule();
        }
      }, delay);
    };
    const resume = () => {
      delay = 4000;
      schedule();
      if (document.hidden) instance.suspend();
      else void instance.resumeFromHost();
    };
    schedule();
    window.addEventListener("online", resume);
    // Opening the keyboard or focusing a field is not a new app session.
    const pageShow = (event: PageTransitionEvent) => {
      if (event.persisted) resume();
    };
    window.addEventListener("pageshow", pageShow);
    document.addEventListener("visibilitychange", resume);
    return () => {
      alive = false;
      window.clearTimeout(timer);
      instance.dispose();
      controller.current = null;
      window.removeEventListener("online", resume);
      window.removeEventListener("pageshow", pageShow);
      document.removeEventListener("visibilitychange", resume);
    };
  }, [platform]);

  const testLogout = syntheticOnly()
    ? () => void controller.current?.logout()
    : undefined;
  const [direction, setDirection] = useState<"forward" | "back">("forward");
  const previous = !syntheticOnly()
    ? () => {
        setDirection("back");
        void controller.current?.back();
      }
    : undefined;
  const forward = () => setDirection("forward");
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
      screen = syntheticOnly() ? (
        <RegistrationFrame
          footer={
            <PrimaryAction
              onClick={() => {
                const proof = platform.getLaunchProof();
                if (proof) void controller.current?.authenticate(proof);
              }}
            >
              Согласен на тест
            </PrimaryAction>
          }
        >
          <div className="reg-heading">
            <h1>Тестовая регистрация</h1>
            <p>Используйте только синтетические данные.</p>
          </div>
        </RegistrationFrame>
      ) : null;
      break;
    case "group":
      screen = (
        <AcademicGroupStep
          onBack={testLogout}
          onPrevious={previous}
          backLabel="Выйти"
          registration={view.registration}
          contextKey={view.contextKey}
          catalog={view.catalog}
          initialGroup={view.initialGroup}
          editingGroup={view.editingGroup}
          pendingPrevious={view.pendingPrevious}
          submitting={view.submitting}
          issue={view.issue}
          onEdit={(group) => controller.current?.editGroup(group)}
          onSubmit={(input) => {
            forward();
            void controller.current?.saveGroup(input);
          }}
          onResolve={(action) => void controller.current?.resolve(action)}
          onContinueSaved={retry}
          onFeedback={feedback}
        />
      );
      break;
    case "account":
      screen = (
        <UniversityAccountStep
          onPrevious={previous}
          registration={view.registration}
          contextKey={view.contextKey}
          documents={view.documents}
          account={view.account}
          loginDraft={controller.current?.loginDraft()}
          onEditLogin={(value) => controller.current?.editLogin(value)}
          savedInput={controller.current?.savedFields()}
          pendingPrevious={view.pendingPrevious}
          draftEntry={view.draftEntry}
          submitting={view.submitting}
          issue={view.issue}
          onSubmit={(input) => {
            forward();
            void controller.current?.saveAccount(input);
          }}
          onRemove={() => void controller.current?.removeAccount()}
          onResolve={(action) => void controller.current?.resolve(action)}
          onContinueSaved={() => {
            forward();
            void controller.current?.continueAccount();
          }}
          onFeedback={feedback}
        />
      );
      break;
    case "completion":
      screen = (
        <CompletionView
          state={view.state}
          onPrevious={previous}
          previousDisabled={view.busy}
          onOpenTelegram={() =>
            void controller.current?.connectionIntent("open")
          }
          onCheck={() => {
            forward();
            void controller.current?.connectionIntent("check");
          }}
          onConfirmChat={() => {
            forward();
            void controller.current?.connectionIntent("confirm");
          }}
          onCancelChat={() =>
            void controller.current?.connectionIntent("cancel")
          }
          onRestartConnection={() =>
            void controller.current?.connectionIntent("restart")
          }
          onRefreshConnection={() =>
            void controller.current?.connectionIntent("refresh")
          }
          onContinue={() => {
            forward();
            void controller.current?.continueCompletion();
          }}
          onRetryPreparation={retry}
          onEnterApp={() => void controller.current?.enterApp()}
        />
      );
      break;
    case "home":
      screen = (
        <RegistrationFrame
          footer={
            testLogout && (
              <PrimaryAction onClick={testLogout}>Выйти</PrimaryAction>
            )
          }
        >
          <div className="reg-heading">
            <h1>Главная</h1>
            <p>StudGroup</p>
          </div>
        </RegistrationFrame>
      );
      break;
    default:
      screen = (
        <IdentityView
          state={view}
          onSubmit={(name) => {
            forward();
            void controller.current?.save(name);
          }}
          onEdit={(name) => controller.current?.editName(name)}
          onRetry={retry}
          onFeedback={feedback}
        />
      );
  }
  return (
    <RegistrationFrame
      composed
      direction={direction}
      intro
      introReady={view.kind !== "launching" && view.kind !== "loading"}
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
