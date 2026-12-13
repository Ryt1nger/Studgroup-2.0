import { ApiFailure } from "../../shared/api/client";
import type { createRegistrationApi, RegistrationState } from "./api";
import type { IdentityViewState } from "./IdentityView";
import {
  classifyAcademicFailure,
  type createAcademicGroupApi,
  type InstitutionCatalog,
} from "./academic/api";
import {
  classifyUniversityAccountFailure,
  makeConsentAcceptances,
  type createUniversityAccountApi,
  type AccountOperation,
  type ConsentDocuments,
  type UniversityAccount,
} from "./academic/universityAccountApi";

type Api = ReturnType<typeof createRegistrationApi>;
export interface RegistrationFeatures {
  academic: ReturnType<typeof createAcademicGroupApi>;
  account: ReturnType<typeof createUniversityAccountApi>;
}
type AccountInput = {
  login: string;
  password: string;
  dataProcessing: boolean;
  accountAccess: boolean;
};
type Institution = InstitutionCatalog["institutions"][number];
export type RegistrationView =
  | Exclude<IdentityViewState, { kind: "saved" }>
  | { kind: "consent" }
  | {
      kind: "group";
      contextKey: number;
      institution: Institution;
      initialGroup: string;
      submitting: boolean;
      error?: "invalid-group" | "unavailable";
    }
  | {
      kind: "account";
      contextKey: number;
      groupCode: string;
      documents: ConsentDocuments;
      submitting: boolean;
      error?: boolean;
    }
  | {
      kind: "connection-pending";
      groupCode: string;
      account: UniversityAccount;
    };

// Single owner of session, routing and all request lifetimes. No credential
// replay queue or storage. Canonical state is the sole source of progress.
export function createRegistrationController(
  api: Api,
  publish: (view: RegistrationView) => void,
  { academic, account }: RegistrationFeatures,
) {
  let confirmed: RegistrationState | undefined;
  let active: AbortController | undefined;
  let draft: string | undefined;
  let groupDraft = "";
  let accountOperation: AccountOperation | undefined;
  let accountSnapshot: UniversityAccount | undefined;
  let logoutContext: string | undefined;
  let epoch = 0;
  let formKey = 0;
  let accepted = false;
  let stopped = false;
  let expiry: ReturnType<typeof setTimeout> | undefined;
  let view: RegistrationView = { kind: "consent" };
  const emit = (next: RegistrationView) => {
    if (stopped) return;
    view = next;
    publish(next);
  };
  const invalidate = () => {
    active?.abort();
    active = undefined;
    academic.invalidate();
    account.invalidate();
  };
  const cancel = () => {
    invalidate();
    epoch++;
    clearTimeout(expiry);
  };
  const clearPrivate = () => {
    confirmed = undefined;
    draft = undefined;
    groupDraft = "";
    accountOperation = undefined;
    accountSnapshot = undefined;
  };
  const reset = (message: string) => {
    cancel();
    clearPrivate();
    logoutContext = undefined;
    accepted = false;
    emit({ kind: "auth-error", message, retryable: false });
  };
  const start = () => {
    invalidate();
    const request = new AbortController();
    active = request;
    return request;
  };
  const current = (request: AbortController) =>
    !stopped && active === request && !request.signal.aborted;
  const check = (result: RegistrationState, expected: RegistrationState) => {
    if (
      result.registration_session_id !== expected.registration_session_id ||
      result.user_id !== expected.user_id ||
      (expected.academic_group &&
        result.academic_group?.id !== expected.academic_group.id)
    ) {
      reset("Контекст сессии изменился. Откройте приложение заново.");
      return false;
    }
    return true;
  };
  const adopt = (state: RegistrationState) => {
    if (
      !Number.isFinite(Date.parse(state.session_expires_at)) ||
      Date.parse(state.session_expires_at) <= Date.now()
    ) {
      reset("Сессия истекла. Откройте приложение заново.");
      return false;
    }
    confirmed = state;
    clearTimeout(expiry);
    expiry = setTimeout(
      () => reset("Сессия истекла. Откройте приложение заново."),
      Date.parse(state.session_expires_at) - Date.now(),
    );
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
    } else if (prior && view.kind === "name" && adopt(prior)) {
      emit({
        kind: "name",
        contextKey: epoch,
        initialName: draft ?? prior.display_name ?? "",
        submitting: false,
        error: message(error),
      });
    } else {
      emit({ kind: "auth-error", message: message(error), retryable: !!prior });
    }
  };

  // Serial reads: catalog or both consent documents/account state. Abort
  // guards before every render keep late writes and reads out of new contexts.
  async function render(
    state: RegistrationState,
    request: AbortController,
    problem?: "group" | "account",
  ) {
    if (!current(request) || !adopt(state)) return;
    const scope = { state, signal: request.signal };
    if (state.next_step === "display_name") {
      active = undefined;
      emit({
        kind: "name",
        contextKey: epoch,
        initialName: draft ?? state.display_name ?? "",
        submitting: false,
      });
      return;
    }
    draft = undefined;
    if (state.next_step === "academic_group") {
      const catalog = await academic.institutions(scope);
      if (!current(request)) return;
      const institution = catalog.institutions.find(
        (item) => item.id === "ranepa",
      );
      if (!institution) {
        active = undefined;
        emit({
          kind: "auth-error",
          message: "РАНХиГС сейчас недоступна для регистрации.",
          retryable: true,
        });
        return;
      }
      active = undefined;
      emit({
        kind: "group",
        contextKey: ++formKey,
        institution,
        initialGroup: groupDraft,
        submitting: false,
        error: problem === "group" ? "unavailable" : undefined,
      });
      return;
    }
    groupDraft = "";
    const group = state.academic_group;
    if (!group) throw new ApiFailure("invalid-response");
    // A previous ambiguous LK write may still have committed. GET first;
    // never replay credentials. No receipt is inferred from a revision.
    if (accountOperation) {
      const recovered = await account.recover(scope, accountOperation);
      if (!current(request) || !check(recovered.registration, state)) return;
      state = recovered.registration;
      if (!adopt(state)) return;
      accountSnapshot = recovered.account;
      accountOperation = undefined;
    } else {
      const snapshot = await account.state(scope);
      if (!current(request)) return;
      accountSnapshot = snapshot;
    }
    if (state.next_step === "bot_connection") {
      active = undefined;
      emit({
        kind: "connection-pending",
        groupCode: group.group_code,
        account: accountSnapshot,
      });
      return;
    }
    if (state.next_step !== "university_account")
      throw new ApiFailure("invalid-response");
    if (accountSnapshot.credentials_status === "saved") {
      // Do not silently overwrite an account if the canonical state and
      // account snapshot disagree. Reconciliation, not automatic mutation.
      active = undefined;
      emit({
        kind: "auth-error",
        message: "Реквизиты уже сохранены. Обновите состояние регистрации.",
        retryable: true,
      });
      return;
    }
    const documents = await account.documents({
      state,
      signal: request.signal,
    });
    if (!current(request)) return;
    active = undefined;
    emit({
      kind: "account",
      contextKey: ++formKey,
      groupCode: group.group_code,
      documents,
      submitting: false,
      error: problem === "account",
    });
  }

  async function restore(
    prior: RegistrationState,
    request: AbortController,
    problem?: "group" | "account",
  ) {
    const result = await api.state(
      prior.registration_session_id,
      request.signal,
    );
    if (!current(request) || !check(result, prior)) return;
    await render(result, request, problem);
  }

  return {
    async authenticate(proof: string) {
      if (stopped || view.kind !== "consent") return;
      cancel();
      clearPrivate();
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
        // A successful POST alone is not proof of the received cookie.
        const restored = await api.state(
          state.registration_session_id,
          request.signal,
        );
        if (!current(request) || !check(restored, state)) return;
        await render(restored, request);
      } catch (error) {
        if (!current(request)) return;
        if (confirmed) failed(error, request, confirmed);
        else reset(message(error) + " Откройте приложение заново.");
      }
    },
    async resume() {
      if (stopped || logoutContext || !accepted || !confirmed) return;
      const prior = confirmed;
      const request = start();
      emit({ kind: "loading" });
      try {
        await restore(prior, request);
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
      draft = name;
      const request = start();
      emit({ ...view, submitting: true, error: undefined });
      try {
        const result = await api.save(
          prior.registration_session_id,
          { display_name: name },
          request.signal,
        );
        if (!current(request) || !check(result, prior)) return;
        if (result.next_step === "display_name" || !result.display_name) {
          reset("Сервер не подтвердил сохранение. Откройте приложение заново.");
          return;
        }
        // Hide old name while reading the next step's authoritative data.
        emit({ kind: "loading" });
        await render(result, request);
      } catch (error) {
        failed(error, request, prior);
      }
    },
    editGroup(group: string) {
      if (!stopped && confirmed && view.kind === "group" && !view.submitting)
        groupDraft = group;
    },
    async saveGroup(group: string) {
      if (
        stopped ||
        active ||
        !confirmed ||
        view.kind !== "group" ||
        confirmed.next_step !== "academic_group"
      )
        return;
      const prior = confirmed;
      const oldView = view;
      groupDraft = group;
      const request = start();
      emit({ ...oldView, submitting: true, error: undefined });
      try {
        const result = await academic.save(
          { state: prior, signal: request.signal },
          { institution_id: oldView.institution.id, group_code: group },
        );
        if (!current(request) || !check(result, prior)) return;
        emit({ kind: "loading" });
        await render(result, request);
      } catch (error) {
        if (!current(request)) return;
        const category = classifyAcademicFailure(error);
        if (category === "reauthenticate" || category === "blocked") {
          reset(
            "Сессия недействительна или регистрация недоступна. Откройте приложение заново.",
          );
        } else if (
          category === "invalid-group" ||
          category === "invalid-request"
        ) {
          active = undefined;
          emit({
            ...oldView,
            initialGroup: group,
            submitting: false,
            error: "invalid-group",
          });
        } else {
          // Ambiguous write / step conflict: GET first, no implicit PUT retry.
          emit({ kind: "loading" });
          try {
            await restore(prior, request, "group");
          } catch (recoveryError) {
            failed(recoveryError, request, prior);
          }
        }
      }
    },
    async saveAccount(input: AccountInput) {
      if (
        stopped ||
        active ||
        !confirmed ||
        view.kind !== "account" ||
        confirmed.next_step !== "university_account" ||
        !accountSnapshot ||
        accountSnapshot.credentials_status !== "not_saved"
      )
        return;
      const prior = confirmed;
      const oldView = view;
      const request = start();
      const scope = { state: prior, signal: request.signal };
      emit({ ...oldView, submitting: true, error: false });
      try {
        const consents = makeConsentAcceptances(oldView.documents, {
          university_account_storage: input.dataProcessing,
          university_account_access: input.accountAccess,
        });
        const operation = account.begin(scope, "save", accountSnapshot);
        accountOperation = operation;
        await account.save(scope, operation, {
          login: input.login,
          password: input.password,
          consents,
        });
        if (!current(request)) return;
        emit({ kind: "loading" });
        await restore(prior, request);
      } catch (error) {
        if (!current(request)) return;
        const category = classifyUniversityAccountFailure(error);
        if (category === "reauthenticate" || category === "blocked") {
          reset(
            "Сессия недействительна или регистрация недоступна. Откройте приложение заново.",
          );
        } else {
          // Reconcile before re-entry; reload exact documents and reset both
          // checkboxes. A fresh explicit intent uses a new CAS operation.
          emit({ kind: "loading" });
          try {
            await restore(prior, request, "account");
          } catch (recoveryError) {
            failed(recoveryError, request, prior);
          }
        }
      }
    },
    async logout() {
      if (stopped) return;
      const context = logoutContext ?? confirmed?.registration_session_id;
      if (!context) return;
      logoutContext = context;
      clearPrivate();
      accepted = false;
      clearTimeout(expiry);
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
      clearPrivate();
      logoutContext = undefined;
      accepted = false;
    },
  };
}
