import { ApiFailure } from "../../shared/api/client";
import type { createRegistrationApi, RegistrationState } from "./api";
import type { IdentityViewState } from "./IdentityView";

type Api = ReturnType<typeof createRegistrationApi>;
export type RegistrationView = IdentityViewState | { kind: "consent" };

export function createRegistrationController(
  api: Api,
  publish: (view: RegistrationView) => void,
) {
  let confirmed: RegistrationState | undefined;
  let active: AbortController | undefined;
  let draft: string | undefined;
  let logoutContext: string | undefined;
  let epoch = 0;
  let accepted = false;
  let stopped = false;
  let expiry: ReturnType<typeof setTimeout> | undefined;
  let view: RegistrationView = { kind: "consent" };
  const emit = (next: RegistrationView) => {
    if (stopped) return;
    view = next;
    publish(next);
  };
  const cancel = () => {
    active?.abort();
    active = undefined;
    epoch++;
    clearTimeout(expiry);
  };
  const reset = (message: string) => {
    cancel();
    confirmed = undefined;
    draft = undefined;
    logoutContext = undefined;
    accepted = false;
    emit({ kind: "auth-error", message, retryable: false });
  };
  const start = () => {
    active?.abort();
    const request = new AbortController();
    active = request;
    return request;
  };
  const current = (request: AbortController) =>
    !stopped && active === request && !request.signal.aborted;
  const render = (state: RegistrationState, error?: string) => {
    if (Date.parse(state.session_expires_at) <= Date.now()) {
      reset("Сессия истекла. Откройте приложение заново.");
      return;
    }
    confirmed = state;
    clearTimeout(expiry);
    expiry = setTimeout(
      () => reset("Сессия истекла. Откройте приложение заново."),
      Date.parse(state.session_expires_at) - Date.now(),
    );
    if (state.next_step === "academic_group") {
      draft = undefined;
      emit({ kind: "saved" });
    } else
      emit({
        kind: "name",
        contextKey: epoch,
        initialName: draft ?? state.display_name ?? "",
        submitting: false,
        error,
      });
  };
  const check = (result: RegistrationState, expected: RegistrationState) => {
    if (
      result.registration_session_id !== expected.registration_session_id ||
      result.user_id !== expected.user_id
    ) {
      reset("Контекст сессии изменился. Откройте приложение заново.");
      return false;
    }
    return true;
  };
  const message = (error: unknown) => {
    if (error instanceof ApiFailure) {
      if (error.kind === "offline" || error.kind === "network")
        return "Нет подключения. Проверьте сеть и повторите.";
      if (error.status === 422) return "Проверьте имя и повторите.";
      if (error.status === 503)
        return "Сервис временно недоступен. Повторите позже.";
    }
    return "Не удалось выполнить запрос. Повторите позже.";
  };
  const failed = (
    error: unknown,
    request: AbortController,
    prior?: RegistrationState,
  ) => {
    if (!current(request)) return;
    active = undefined;
    if (
      error instanceof ApiFailure &&
      (error.status === 401 ||
        error.status === 409 ||
        error.kind === "invalid-response")
    ) {
      reset("Сессия недействительна. Откройте приложение заново.");
      return;
    }
    if (logoutContext) {
      emit({
        kind: "auth-error",
        message: "Не удалось выйти. " + message(error),
        retryable: true,
      });
    } else if (prior && view.kind === "name") render(prior, message(error));
    else {
      // Hide all profile fields while state is unverified.
      emit({ kind: "auth-error", message: message(error), retryable: !!prior });
    }
  };
  return {
    async authenticate(proof: string) {
      if (stopped || view.kind !== "consent") return;
      cancel();
      confirmed = undefined;
      draft = undefined;
      accepted = true;
      const request = start();
      emit({ kind: "loading" });
      try {
        const state = await api.authenticate(
          {
            init_data: proof,
            test_consent: {
              accepted: true,
              version: "identity-profile-test-v1",
            },
          },
          request.signal,
        );
        if (!current(request)) return;
        // A successful POST is not enough: verify the browser received its cookie.
        const restored = await api.state(
          state.registration_session_id,
          request.signal,
        );
        if (!current(request) || !check(restored, state)) return;
        active = undefined;
        render(restored);
      } catch (error) {
        if (!current(request)) return;
        reset(message(error) + " Откройте приложение заново.");
      }
    },
    async resume() {
      if (stopped || logoutContext || !accepted || !confirmed) return;
      const prior = confirmed;
      const request = start();
      // Revalidate on foreground/reconnect, even if an old write is in flight.
      // Its response is ignored; the server decides what actually committed.
      emit({ kind: "loading" });
      try {
        const result = await api.state(
          prior.registration_session_id,
          request.signal,
        );
        if (!current(request) || !check(result, prior)) return;
        active = undefined;
        render(result);
      } catch (error) {
        failed(error, request, prior);
      }
    },
    editName(name: string) {
      if (!stopped && confirmed && view.kind === "name" && !view.submitting)
        draft = name;
    },
    async save(name: string) {
      if (stopped || active || !confirmed || view.kind !== "name") return;
      const prior = confirmed;
      draft ??= name;
      const request = start();
      emit({ ...view, submitting: true, error: undefined });
      try {
        const result = await api.save(
          prior.registration_session_id,
          { display_name: name },
          request.signal,
        );
        if (!current(request) || !check(result, prior)) return;
        if (result.next_step !== "academic_group" || !result.display_name) {
          reset("Сервер не подтвердил сохранение. Откройте приложение заново.");
          return;
        }
        active = undefined;
        render(result);
      } catch (error) {
        failed(error, request, prior);
      }
    },
    async logout() {
      if (stopped || active) return;
      const context = logoutContext ?? confirmed?.registration_session_id;
      if (!context) return;
      // Once logout is requested, retain only the context for an explicit retry.
      // Never restore the old profile on reconnect, even if DELETE failed.
      logoutContext = context;
      confirmed = undefined;
      draft = undefined;
      accepted = false;
      const request = start();
      emit({ kind: "loading" });
      try {
        await api.logout(context, request.signal);
        if (!current(request)) return;
        reset("Вы вышли. Откройте приложение заново.");
      } catch (error) {
        failed(error, request);
      }
    },
    async retry() {
      if (logoutContext) await this.logout();
      else await this.resume();
    },
    dispose() {
      stopped = true;
      cancel();
      confirmed = undefined;
      draft = undefined;
      logoutContext = undefined;
      accepted = false;
    },
  };
}
