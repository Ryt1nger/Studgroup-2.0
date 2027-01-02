import { ApiFailure, type createApiClient } from "../../shared/api/client";
import {
  decodeState,
  type createRegistrationApi,
  type RegistrationState,
} from "./api";
import type { IdentityViewState } from "./IdentityView";
import {
  accountIssue,
  groupIssue,
  type AcademicIssue,
  type createAcademicIntegration,
} from "./academic/integration";
import type { AcademicGroupInput, InstitutionCatalog } from "./academic/api";
import type {
  AccountOperation,
  ConsentDocuments,
  SaveAccount,
  UniversityAccount,
} from "./academic/universityAccountApi";
import { createCompletionApi, type ConnectionState } from "./completion/api";
import {
  connectionFailure,
  connectionView,
  executeConnectionIntent,
  type ConnectionIntent,
} from "./completion/model";
import {
  createPreparationApi,
  preparationView,
  type PreparationProjection,
} from "./completion/preparation";
import type { CompletionState } from "./completion/CompletionView";

type Api = ReturnType<typeof createRegistrationApi>;
type Academic = ReturnType<typeof createAcademicIntegration>;
type AccountInput = Pick<SaveAccount, "login" | "password" | "consents">;
export type RegistrationView =
  | Exclude<IdentityViewState, { kind: "saved" }>
  | { kind: "consent" }
  | {
      kind: "group";
      registration: RegistrationState;
      contextKey: number;
      catalog?: InstitutionCatalog;
      initialGroup: string;
      editingGroup?: boolean;
      pendingPrevious?: boolean;
      submitting: boolean;
      issue?: AcademicIssue;
    }
  | {
      kind: "account";
      registration: RegistrationState;
      contextKey: number;
      account?: UniversityAccount;
      documents?: ConsentDocuments;
      pendingPrevious?: boolean;
      draftEntry?: boolean;
      submitting: boolean;
      issue?: AcademicIssue;
    }
  | { kind: "completion"; state: CompletionState; busy?: boolean }
  | { kind: "home" };

// This is the single session/controller owner. All feature adapters are
// scoped operations. The durable server state and current admission decision
// are authoritative. No credentials or session data in browser storage.
export function createRegistrationController(
  api: Api,
  publish: (view: RegistrationView) => void,
  {
    academic,
    client,
    clientLaunch = false,
    openLink,
  }: {
    academic: Academic;
    client: ReturnType<typeof createApiClient>;
    clientLaunch?: boolean;
    openLink?: (url: string) => void;
  },
) {
  let confirmed: RegistrationState | undefined;
  let active: AbortController | undefined;
  let draft: string | undefined;
  let groupDraft = "";
  let formCatalog: InstitutionCatalog | undefined;
  let review: "name" | "group" | "account" | undefined;
  let accountOperation: AccountOperation | undefined;
  let accountSnapshot: UniversityAccount | undefined;
  let accountDocs: ConsentDocuments | undefined;
  // Only for editing in this live controller, never serialized or returned by the API.
  let loginDraft: string | undefined;
  let savedInput: Pick<AccountInput, "login" | "password"> | undefined;
  let pendingWrite: AbortController | undefined;
  let loginProbe: AbortController | undefined;
  function cancelProbe() {
    loginProbe?.abort();
    loginProbe = undefined;
  }
  let writingName: string | undefined;
  let pendingIntent: "open" | "check" | undefined;
  let checkingBot = false;
  let reviewingConnection = false;
  let opening = 0;
  let openTimer: ReturnType<typeof setTimeout> | undefined;
  let lastOpen = -Infinity;
  let revalidating: AbortController | undefined;
  function cancelOpening() {
    clearTimeout(openTimer);
    openTimer = undefined;
    opening++;
    pendingIntent = undefined;
  }
  function waitForLink() {
    if (openTimer !== undefined) return;
    openTimer = setTimeout(() => {
      cancelOpening();
      if (view.kind === "completion" && view.state.kind === "install")
        emit({
          kind: "completion",
          state: { kind: "install", openError: true },
        });
    }, 8000);
    emit({ kind: "completion", state: { kind: "install", opening: true } });
  }
  type Issued = Awaited<
    ReturnType<ReturnType<typeof createCompletionApi>["issue"]>
  >;
  let launch:
    | { signal: AbortController; issued?: Issued; promise: Promise<Issued> }
    | undefined;
  function forgetLaunch() {
    cancelOpening();
    lastOpen = -Infinity;
    launch?.signal.abort();
    launch = undefined;
    pendingIntent = undefined;
    checkingBot = false;
  }
  function prepareLaunch(state: RegistrationState) {
    if (
      launch?.issued &&
      Date.parse(launch.issued.expires_at) <= Date.now() + 5000
    )
      forgetLaunch();
    if (launch) return launch;
    const signal = new AbortController();
    const promise = createCompletionApi(client, context(state)).issue(
      signal.signal,
    );
    const entry: {
      signal: AbortController;
      issued?: Issued;
      promise: Promise<Issued>;
    } = { signal, promise };
    launch = entry;
    void promise.then(
      (issued) => {
        if (launch !== entry) return;
        entry.issued = issued;
        if (pendingIntent === "open" && active && !revalidating) openPrepared();
      },
      (error) => {
        if (launch !== entry) return;
        launch = undefined;
        if (sessionFailure(error))
          reset("Сессия недействительна. Откройте приложение заново.");
      },
    );
    return entry;
  }
  function openPrepared() {
    const issued = launch?.issued;
    if (
      !issued?.launch_url ||
      !openLink ||
      !confirmed ||
      revalidating ||
      Date.parse(confirmed.session_expires_at) <= Date.now() ||
      issued.connection.group_id !== confirmed.academic_group?.id ||
      (typeof document !== "undefined" && document.hidden) ||
      stopped ||
      review ||
      view.kind !== "completion" ||
      view.state.kind !== "install" ||
      Date.parse(issued.expires_at) <= Date.now() + 5000
    )
      return false;
    cancelOpening();
    connection = issued.connection;
    try {
      if (performance.now() - lastOpen >= 600) {
        openLink(issued.launch_url);
        lastOpen = performance.now();
      }
      emit({ kind: "completion", state: { kind: "install" } });
    } catch {
      emit({ kind: "completion", state: { kind: "install", openError: true } });
    }
    return true;
  }
  function preparingBot(): CompletionState {
    return {
      kind: "preparing",
      telegram: "running",
      checkingOnly: true,
      canComplete: false,
      ...(preparation && Object.values(preparation.rows).includes("error")
        ? { failed: true, captchaFailed: !!preparation.captchaFailed }
        : {}),
      rows: preparation?.rows ?? {
        lk: "pending",
        "group-schedule": "pending",
        "personal-schedule": "pending",
        attendance: "pending",
        performance: "pending",
        admission: "pending",
      },
    };
  }
  let connection: ConnectionState | undefined;
  let preparation: PreparationProjection | undefined;
  let logoutContext: string | undefined;
  let epoch = 0;
  let formKey = 0;
  let accepted = false;
  let stopped = false;
  let entered = false;
  let expiry: ReturnType<typeof setTimeout> | undefined;
  let view: RegistrationView = { kind: "consent" };

  const reviewingEarlierStep = () =>
    view.kind === "group" || view.kind === "name";
  const emit = (next: RegistrationView) => {
    if (stopped) return;
    view = next;
    publish(next);
  };
  const invalidate = () => {
    cancelProbe();
    active?.abort();
    revalidating = undefined;
    active = undefined;
    academic.invalidate();
    connection = undefined;
    preparation = undefined;
  };
  const clearPrivate = () => {
    loginDraft = undefined;
    forgetLaunch();
    pendingWrite = undefined;
    writingName = undefined;
    accountDocs = undefined;
    savedInput = undefined;
    reviewingConnection = false;
    confirmed = undefined;
    draft = undefined;
    groupDraft = "";
    formCatalog = undefined;
    review = undefined;
    accountOperation = undefined;
    accountSnapshot = undefined;
    entered = false;
  };
  const reset = (message: string) => {
    invalidate();
    clearTimeout(expiry);
    epoch++;
    clearPrivate();
    accepted = false;
    logoutContext = undefined;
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
  const check = (
    result: RegistrationState,
    expected: RegistrationState,
    allowGroupChange = false,
  ) => {
    if (
      result.user_id !== expected.user_id ||
      result.registration_session_id !== expected.registration_session_id ||
      (!allowGroupChange &&
        expected.academic_group &&
        (result.academic_group?.id !== expected.academic_group.id ||
          result.academic_group.group_code !==
            expected.academic_group.group_code ||
          result.academic_group.institution_id !==
            expected.academic_group.institution_id))
    ) {
      reset("Контекст сессии изменился. Откройте приложение заново.");
      return false;
    }
    return true;
  };
  const adopt = (state: RegistrationState) => {
    const remaining = Date.parse(state.session_expires_at) - Date.now();
    if (!Number.isFinite(remaining) || remaining <= 0) {
      reset("Сессия истекла. Откройте приложение заново.");
      return false;
    }
    confirmed = state;
    clearTimeout(expiry);
    expiry = setTimeout(
      () => reset("Сессия истекла. Откройте приложение заново."),
      remaining,
    );
    if (state.access_scope !== "product") entered = false;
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
  const sessionFailure = (error: unknown) =>
    error instanceof ApiFailure &&
    (error.status === 401 ||
      error.kind === "invalid-response" ||
      (error.status === 409 &&
        (!error.serverError?.code ||
          error.serverError.code === "session_context_mismatch")));
  const failed = (
    error: unknown,
    request: AbortController,
    prior?: RegistrationState,
  ) => {
    if (!current(request)) return;
    active = undefined;
    revalidating = undefined;
    cancelOpening();
    connection = undefined;
    preparation = undefined;
    if (sessionFailure(error)) {
      reset("Сессия недействительна. Откройте приложение заново.");
      return;
    }
    if (
      view.kind === "completion" &&
      view.state.kind === "preparing" &&
      "rows" in view.state &&
      error instanceof ApiFailure &&
      (error.kind === "network" ||
        error.kind === "offline" ||
        error.status === 503)
    ) {
      // Keep the last statuses, but never trust stale admission.
      emit({
        kind: "completion",
        state: {
          ...view.state,
          canComplete: false,
          offline: true,
          serviceUnavailable: error.status === 503,
        },
      });
      return;
    }
    if (logoutContext) {
      emit({
        kind: "auth-error",
        message: "Не удалось выйти. " + message(error),
        retryable: true,
      });
    } else if (
      prior &&
      view.kind === "name" &&
      (confirmed?.next_step === "display_name" || review === "name") &&
      adopt(prior)
    ) {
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
  const context = (state: RegistrationState) => {
    if (!state.academic_group) throw new ApiFailure("invalid-response");
    return {
      sessionId: state.registration_session_id,
      userId: state.user_id,
      groupId: state.academic_group.id,
    };
  };
  const publishCompletion = (state: CompletionState) => {
    active = undefined;
    emit({ kind: "completion", state });
  };
  const lkBlocked = (p: PreparationProjection) =>
    p.blockers.some(
      (code) =>
        code === "university_consent_required" ||
        code === "university_verification_required" ||
        code === "academic_enrollment_required" ||
        code === "personal_evidence_changed",
    );

  async function showRejectedAccount(
    state: RegistrationState,
    request: AbortController,
  ) {
    loginDraft = savedInput?.login ?? loginDraft;
    savedInput = undefined;
    review = "account";
    forgetLaunch();
    await renderAccount(state, request, {
      field: "credentials",
      action: "edit",
      message: "Неверно указаны логин или пароль. Введите реквизиты заново.",
    });
  }
  async function renderAccount(
    state: RegistrationState,
    request: AbortController,
    issue?: AcademicIssue,
  ) {
    const scope = { state, signal: request.signal };
    if (clientLaunch && accountOperation?.action === "save") {
      // A manual return through earlier steps must use the same receipt check.
      return reconcileSave(
        state,
        request,
        view.kind === "account"
          ? view
          : {
              kind: "account",
              registration: state,
              contextKey: ++formKey,
              account: accountSnapshot,
              documents: accountDocs,
              submitting: true,
            },
      );
    }
    if (accountOperation) {
      const operation = accountOperation;
      const recovered = await academic.recoverAccount(scope, operation);
      if (!current(request) || !check(recovered.registration, state)) return;
      state = recovered.registration;
      if (!adopt(state)) return;
      accountOperation = undefined;
      accountSnapshot = recovered.account;
      if (
        state.next_step !== "university_account" &&
        (operation.action !== "save" || recovered.revisionChanged) &&
        recovered.account.credentials_status === "saved" &&
        recovered.account.storage_consent_status === "accepted" &&
        recovered.account.access_consent_status === "accepted"
      ) {
        await render(state, request);
        return;
      }
    }
    const result = await academic.loadAccount({
      state,
      signal: request.signal,
    });
    if (
      !current(request) ||
      !check(result.registration, state) ||
      !adopt(result.registration)
    )
      return;
    if (accountSnapshot?.revision !== result.account.revision)
      savedInput = undefined;
    accountSnapshot = result.account;
    accountDocs = result.documents;
    const pendingForm =
      view.kind === "account" &&
      view.pendingPrevious &&
      view.registration.registration_session_id ===
        result.registration.registration_session_id;
    const sameDraft =
      view.kind === "account" &&
      view.draftEntry &&
      view.registration.registration_session_id ===
        result.registration.registration_session_id &&
      view.registration.academic_group?.id ===
        result.registration.academic_group?.id &&
      view.account?.revision === result.account.revision &&
      JSON.stringify(view.documents) === JSON.stringify(result.documents);
    active = undefined;
    emit({
      kind: "account",
      draftEntry: Boolean(pendingForm || sameDraft),
      registration: result.registration,
      contextKey:
        view.kind === "account" &&
        (pendingForm ||
          sameDraft ||
          (!view.draftEntry &&
            view.registration.registration_session_id ===
              result.registration.registration_session_id &&
            view.registration.academic_group?.id ===
              result.registration.academic_group?.id))
          ? view.contextKey
          : ++formKey,
      account: result.account,
      documents: result.documents,
      submitting: false,
      issue,
    });
  }

  async function render(
    state: RegistrationState,
    request: AbortController,
    issue?: AcademicIssue,
    forceAccount = false,
  ) {
    // Keep the submitted form mounted until the next complete view is ready.
    if (!current(request) || !adopt(state)) return;
    if (state.registration_complete || state.access_scope === "product") {
      review = undefined;
      forgetLaunch();
      savedInput = undefined;
    }
    if (state.next_step === "display_name" || review === "name") {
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
    if (state.next_step === "academic_group" || review === "group") {
      const scope = { state, signal: request.signal };
      const result =
        review === "group"
          ? await academic.loadGroup(scope, true)
          : await academic.loadGroup(scope);
      if (!current(request) || !check(result.registration, state)) return;
      if (
        result.registration.registration_complete ||
        (review !== "group" &&
          result.registration.next_step !== "academic_group")
      ) {
        review = undefined;
        await render(result.registration, request);
        return;
      }
      if (!adopt(result.registration)) return;
      formCatalog = result.catalog;
      active = undefined;
      emit({
        kind: "group",
        registration: result.registration,
        contextKey:
          view.kind === "group" &&
          view.registration.registration_session_id ===
            result.registration.registration_session_id &&
          view.editingGroup === (review === "group")
            ? view.contextKey
            : ++formKey,
        catalog: result.catalog,
        initialGroup: groupDraft,
        editingGroup: review === "group",
        submitting: false,
        issue,
      });
      return;
    }
    groupDraft = "";
    if (
      accountOperation ||
      state.next_step === "university_account" ||
      review === "account" ||
      forceAccount
    ) {
      await renderAccount(state, request, issue);
      return;
    }
    const scope = context(state);
    // A provisional chat observation is not enrollment or product admission.
    // Fetch it before waiting for either independent source.
    let checkedChat = false;
    if (clientLaunch && state.access_scope !== "product") {
      const chatApi = createCompletionApi(client, scope);
      try {
        let status = await chatApi.read(request.signal);
        if (!current(request)) return;
        if (
          status.action === "verify" &&
          (state.registration_complete ||
            (view.kind === "completion" && view.state.kind === "preparing"))
        ) {
          status = await chatApi.verify(request.signal);
          if (!current(request)) return;
          if (state.registration_complete && status.status === "verified") {
            const refreshed = await api.state(
              state.registration_session_id,
              request.signal,
            );
            if (!current(request) || !check(refreshed, state)) return;
            if (refreshed.access_scope === "product") {
              entered = true;
              await render(refreshed, request);
              return;
            }
          }
        }
        connection = status;
        if (status.status !== "verified") {
          if (status.action === "install" || status.action === "await_bot") {
            const intent = pendingIntent;
            pendingIntent = undefined;
            if (intent === "open" && openPrepared()) {
              active = undefined;
              return;
            }
            if (checkingBot && status.action === "await_bot") {
              // Telegram verification gates admission, not visibility of confirmed work.
              const snapshot = await createPreparationApi(
                client,
                scope,
                decodeState,
              ).read(request.signal);
              if (!current(request) || !checkingBot) return;
              if (snapshot.credentialsRejected)
                return showRejectedAccount(state, request);
              if (snapshot.blockers.includes("university_consent_required")) {
                forgetLaunch();
                return renderAccount(state, request);
              }
              preparation = { ...snapshot, canComplete: false };
              publishCompletion(preparingBot());
              return;
            }
            if (
              openLink &&
              status.action === "install" &&
              !intent &&
              !checkingBot
            )
              prepareLaunch(state);
            if (intent) {
              active = undefined;
              await controller.connectionIntent(intent, true);
              return;
            }
            if (checkingBot && status.action === "install") {
              checkingBot = false;
              publishCompletion({
                kind: "check-error",
                path: "install",
                reason: "not-found",
              });
              return;
            }
            publishCompletion({ kind: "install" });
            return;
          }
          const checkNow =
            pendingIntent === "check" && status.action === "verify";
          forgetLaunch();
          if (checkNow) {
            active = undefined;
            await controller.connectionIntent("check");
            return;
          }
          publishCompletion(connectionView(status));
          return;
        }
        const openingChooser =
          pendingIntent === "open" ||
          (view.kind === "completion" &&
            view.state.kind === "install" &&
            view.state.opening);
        forgetLaunch();
        if (openingChooser || reviewingConnection) {
          publishCompletion({ kind: "membership" });
          return;
        }
        checkedChat = true;
      } catch (error) {
        if (!current(request)) return;
        if (pendingIntent === "open" && !sessionFailure(error)) {
          cancelOpening();
          publishCompletion({ kind: "install", openError: true });
          return;
        }
        if (
          sessionFailure(error) ||
          (view.kind === "completion" &&
            view.state.kind === "preparing" &&
            error instanceof ApiFailure &&
            (error.kind === "network" ||
              error.kind === "offline" ||
              error.status === 503))
        )
          failed(error, request, state);
        else publishCompletion(connectionFailure(error));
        return;
      }
    }
    const p = await createPreparationApi(client, scope, decodeState).read(
      request.signal,
    );
    if (!current(request)) return;
    preparation = p;
    // Both independent reads must grant product access before rendering ready
    // or home; a durable completed marker alone is not authorization.
    if (
      state.registration_complete &&
      state.access_scope === "product" &&
      p.admitted &&
      p.blockers.length === 0
    ) {
      if (entered) {
        active = undefined;
        emit({ kind: "home" });
      } else publishCompletion({ kind: "ready" });
      return;
    }
    entered = false;
    if (p.credentialsRejected) return showRejectedAccount(state, request);
    if (p.blockers.includes("university_consent_required")) {
      await renderAccount(state, request, issue);
      return;
    }
    if (checkedChat) {
      const next = preparationView({ ...p, admitted: false });
      if (next.kind === "preparing" && "rows" in next) {
        publishCompletion({ ...next, telegram: "done" });
        return;
      }
    }
    // Personal receipt must precede Telegram prerequisites. Waiting here is
    // actual server job state, not an artificial completion or percent.
    if (lkBlocked(p)) {
      publishCompletion(
        preparationView({ ...p, admitted: false, canComplete: false }),
      );
      return;
    }
    if (
      state.next_step === "bot_connection" ||
      p.blockers.includes("telegram_membership_required")
    ) {
      try {
        const result = await executeConnectionIntent(
          createCompletionApi(client, scope),
          undefined,
          "refresh",
          request.signal,
        );
        if (!current(request)) return;
        connection = result;
        publishCompletion(connectionView(result));
      } catch (error) {
        if (!current(request)) return;
        if (
          sessionFailure(error) ||
          (view.kind === "completion" &&
            view.state.kind === "preparing" &&
            error instanceof ApiFailure &&
            (error.kind === "network" ||
              error.kind === "offline" ||
              error.status === 503))
        )
          failed(error, request, state);
        else publishCompletion(connectionFailure(error));
      }
      return;
    }
    publishCompletion(preparationView({ ...p, admitted: false }));
  }

  async function restore(
    prior: RegistrationState,
    request: AbortController,
    issue?: AcademicIssue,
    forceAccount = false,
  ) {
    const result = await api.state(
      prior.registration_session_id,
      request.signal,
    );
    if (!current(request) || !check(result, prior)) return;
    if (revalidating === request) revalidating = undefined;
    await render(result, request, issue, forceAccount);
  }
  // An ordinary read is not a PUT receipt. Never replay a password or start another
  // worker. The operation stays in memory across offline/online transitions.
  async function reconcileSave(
    prior: RegistrationState,
    request: AbortController,
    old: Extract<RegistrationView, { kind: "account" }>,
  ) {
    const operation = accountOperation;
    if (!operation || !current(request)) return;
    let unchanged = false;
    for (let attempt = 0; attempt < 2; attempt++) {
      if (attempt)
        await new Promise<void>((resolve) => setTimeout(resolve, 350));
      if (!current(request)) return;
      let result;
      try {
        result = await academic.recoverAccount(
          { state: prior, signal: request.signal },
          operation,
          true,
        );
      } catch (error) {
        if (!current(request)) return;
        if (sessionFailure(error)) return failed(error, request, prior);
        unchanged =
          error instanceof ApiFailure &&
          error.serverError?.code === "operation_id_conflict";
        if (
          unchanged ||
          (error instanceof ApiFailure &&
            (error.kind === "network" || error.status === 503))
        )
          continue;
        if (
          error instanceof ApiFailure &&
          error.serverError?.code === "university_account_revision_conflict"
        ) {
          accountOperation = undefined;
          review = "account";
        }
        break;
      }
      if (!current(request) || !check(result.registration, prior)) return;
      const { account, registration } = result;
      unchanged =
        !result.revisionChanged &&
        registration.next_step === "university_account";
      if (!result.revisionChanged) continue;
      if (!adopt(registration)) return;
      accountOperation = undefined;
      accountSnapshot = account;
      if (
        registration.next_step !== "university_account" &&
        account.credentials_status === "saved" &&
        account.storage_consent_status === "accepted" &&
        account.access_consent_status === "accepted"
      ) {
        review = undefined;
        if (openLink && registration.next_step === "bot_connection")
          prepareLaunch(registration);
        emit({ kind: "completion", state: { kind: "install" } });
        try {
          await render(registration, request);
        } catch (error) {
          failed(error, request, registration);
        }
        return;
      }
      break;
    }
    if (!current(request)) return;
    active = undefined;
    if (unchanged) {
      accountOperation = undefined;
      review = "account";
    }
    emit({
      ...old,
      registration: confirmed ?? prior,
      account: accountSnapshot,
      contextKey: ++formKey,
      submitting: false,
      pendingPrevious: false,
      issue: unchanged
        ? {
            action: "edit",
            message:
              "Не удалось подтвердить сохранение. Введите пароль ещё раз.",
          }
        : {
            action: "reload",
            message:
              "Не удалось проверить сохранение. Проверьте подключение и повторите проверку.",
          },
    });
  }

  async function recoverWrite(
    prior: RegistrationState,
    request: AbortController,
    error: unknown,
    kind: "group" | "account",
    old: RegistrationView,
  ) {
    if (!current(request)) return;
    pendingWrite = undefined;
    const issue =
      kind === "group" ? groupIssue(error, true) : accountIssue(error, true);
    if (!issue) return;
    if (issue.action === "reauthenticate" || sessionFailure(error)) {
      reset("Сессия недействительна. Откройте приложение заново.");
      return;
    }
    if (
      clientLaunch &&
      kind === "account" &&
      old.kind === "account" &&
      accountOperation?.action === "save"
    ) {
      if (
        issue.action === "recover" &&
        (!(error instanceof ApiFailure) || error.status !== 409)
      ) {
        await reconcileSave(prior, request, old);
        return;
      }
      // A definite refusal cannot be turned into our success by a later
      // revision from another client. Re-read the form for an explicit edit.
      accountOperation = undefined;
      review = "account";
      if (issue.action === "recover") issue.action = "edit";
    }
    if (kind === "group" && old.kind === "group" && issue.action === "edit") {
      active = undefined;
      emit({ ...old, initialGroup: groupDraft, submitting: false, issue });
      return;
    }
    try {
      await restore(prior, request, issue, kind === "account");
    } catch (recoveryError) {
      failed(recoveryError, request, prior);
    }
  }

  const controller = {
    editLogin(value: string) {
      if (clientLaunch && view.kind === "account") loginDraft = value;
    },
    loginDraft() {
      return clientLaunch && view.kind === "account" ? loginDraft : undefined;
    },
    savedFields() {
      return clientLaunch && view.kind === "account" ? savedInput : undefined;
    },
    async back() {
      if (
        !clientLaunch ||
        stopped ||
        !confirmed ||
        confirmed.registration_complete
      )
        return;
      const prior = confirmed;
      cancelOpening();
      const writing = !!active && pendingWrite === active;
      if (
        view.kind === "completion" &&
        view.state.kind === "preparing" &&
        "rows" in view.state &&
        !view.state.canComplete
      ) {
        // Detach the presentation from the pending check. Only a new save
        // changes a server job. Leaving this screen never cancels collection.
        const membership =
          view.state.telegram === "done" || connection?.mode === "verify";
        reviewingConnection = true;
        pendingIntent = undefined;
        checkingBot = false;
        if (!writing) active = undefined;
        preparation = undefined;
        emit({
          kind: "completion",
          state: membership ? { kind: "membership" } : { kind: "install" },
        });
        return;
      }
      if (view.kind === "group" && !view.submitting) {
        review = "name";
        draft ??= prior.display_name ?? "";
        if (!writing) invalidate();
        emit({
          kind: "name",
          contextKey: epoch,
          initialName: draft,
          submitting: false,
        });
        return;
      } else if (view.kind === "account" && !view.submitting) {
        review = "group";
        groupDraft ||= prior.academic_group?.group_code ?? "";
        if (formCatalog) {
          if (!writing) invalidate();
          emit({
            kind: "group",
            registration: prior,
            contextKey: ++formKey,
            initialGroup: groupDraft,
            catalog: formCatalog,
            editingGroup: true,
            submitting: false,
          });
          return;
        }
        emit({ ...view, submitting: true });
      } else if (
        view.kind === "completion" &&
        (view.state.kind === "install" ||
          view.state.kind === "membership" ||
          view.state.kind === "awaiting-bot")
      ) {
        review = "account";
        pendingIntent = undefined;
        if (accountSnapshot && accountDocs) {
          if (!writing) invalidate();
          emit({
            kind: "account",
            registration: prior,
            contextKey: ++formKey,
            account: accountSnapshot,
            documents: accountDocs,
            submitting: false,
          });
          return;
        }
        emit({
          kind: "account",
          registration: prior,
          contextKey: ++formKey,
          pendingPrevious: true,
          draftEntry: true,
          submitting: false,
        });
      } else return;
      const request = start();
      try {
        await render(prior, request);
      } catch (error) {
        failed(error, request, prior);
      }
    },
    async continueAccount() {
      if (stopped || active || view.kind !== "account" || !confirmed) return;
      review = undefined;
      if (clientLaunch) {
        reviewingConnection = true;
        emit({ kind: "completion", state: { kind: "install" } });
      }
      await controller.resume();
    },
    async authenticate(proof: string) {
      if (stopped || active || view.kind !== "consent") return;
      clearPrivate();
      accepted = true;
      const request = start();
      if (!clientLaunch) emit({ kind: "loading" });
      try {
        const state = await api.authenticate(
          import.meta.env.MODE === "production" || clientLaunch
            ? { init_data: proof }
            : {
                init_data: proof,
                test_consent: {
                  accepted: true,
                  version: "identity-profile-test-v1",
                },
              },
          request.signal,
        );
        if (!current(request)) return;
        // Both requests share the verified session. A catalog outage must
        // not block identity recovery or replace the name form with an error.
        const catalog =
          clientLaunch &&
          !state.registration_complete &&
          state.next_step !== "academic_group"
            ? academic
                .loadGroup({ state, signal: request.signal }, true)
                .catch((error: unknown) => {
                  if (sessionFailure(error)) throw error;
                  return undefined;
                })
            : undefined;
        const [restored, warmed] = await Promise.all([
          api.state(state.registration_session_id, request.signal),
          catalog,
        ]);
        if (!current(request) || !check(restored, state)) return;
        if (warmed && check(warmed.registration, restored))
          formCatalog = warmed.catalog;
        entered =
          restored.registration_complete && restored.access_scope === "product";
        await render(restored, request);
      } catch (error) {
        if (!current(request)) return;
        if (confirmed) failed(error, request, confirmed);
        else reset(message(error) + " Откройте приложение заново.");
      }
    },
    suspend() {
      cancelProbe();
      // A late issue result must never open the chooser on a new foreground.
      // Keep registration writes running. Recheck the session on return.
      if (clientLaunch && (launch || openTimer !== undefined)) {
        const openingNow = openTimer !== undefined;
        if (openingNow) cancelOpening();
        launch?.signal.abort();
        launch = undefined;
        if (
          openingNow &&
          view.kind === "completion" &&
          view.state.kind === "install"
        )
          emit({ kind: "completion", state: { kind: "install" } });
      }
    },
    async resumeFromHost() {
      // A host focus/visibility event must not abort a user-initiated write.
      if (!active && openTimer === undefined) await controller.resume();
    },
    async resume() {
      if (stopped || logoutContext || !accepted || !confirmed) return;
      const prior = confirmed;
      const request = start();
      if (
        clientLaunch &&
        accountOperation?.action === "save" &&
        view.kind === "account"
      ) {
        const old = view;
        emit({ ...old, submitting: true });
        await reconcileSave(prior, request, old);
        return;
      }
      revalidating = request;
      try {
        await restore(prior, request);
      } catch (error) {
        failed(error, request, prior);
      }
    },
    async poll() {
      if (
        stopped ||
        active ||
        !confirmed ||
        loginProbe ||
        openTimer !== undefined
      )
        return;
      // The worker can reject credentials while the user is still on step 4.
      // An idle read must never own the action lock or delay the chooser.
      if (
        clientLaunch &&
        view.kind === "completion" &&
        (view.state.kind === "install" || view.state.kind === "membership") &&
        !view.busy &&
        !reviewingConnection &&
        (!launch || launch.issued) &&
        confirmed.next_step === "bot_connection"
      ) {
        const prior = confirmed;
        const probe = new AbortController();
        loginProbe = probe;
        try {
          const result = await createPreparationApi(
            client,
            context(prior),
            decodeState,
          ).read(probe.signal);
          if (
            loginProbe !== probe ||
            prior !== confirmed ||
            !result.credentialsRejected
          )
            return;
          const request = start();
          try {
            await showRejectedAccount(prior, request);
          } catch (error) {
            failed(error, request, prior);
          }
        } catch (error) {
          if (loginProbe === probe && sessionFailure(error))
            reset("Сессия недействительна. Откройте приложение заново.");
        } finally {
          if (loginProbe === probe) loginProbe = undefined;
        }
        return;
      }
      if (
        view.kind === "completion" &&
        view.state.kind === "preparing" &&
        "rows" in view.state &&
        view.state.telegram === "running" &&
        !checkingBot
      )
        return;
      if (view.kind === "home") {
        const prior = confirmed;
        const request = start();
        try {
          await restore(prior, request);
        } catch (error) {
          failed(error, request, prior);
        }
        return;
      }
      if (view.kind !== "completion") return;
      const state = view.state;
      if (
        state.kind === "ready" ||
        state.kind === "awaiting-bot" ||
        state.kind === "waiting-for-participant" ||
        (state.kind === "preparing" &&
          "rows" in state &&
          !state.canComplete &&
          !state.failed)
      ) {
        // Read-only reconciliation; never issue or repeat a mutation.
        const prior = confirmed;
        const request = start();
        try {
          await restore(prior, request);
        } catch (error) {
          failed(error, request, prior);
        }
      }
    },
    editName(name: string) {
      if (!stopped && confirmed && view.kind === "name" && !view.submitting)
        draft = name;
    },
    async save(name: string) {
      if (stopped || !confirmed || view.kind !== "name") return;
      if (active && pendingWrite === active) {
        if (
          clientLaunch &&
          review === "name" &&
          formCatalog &&
          name === writingName
        ) {
          review = confirmed.academic_group ? "group" : undefined;
          emit({
            kind: "group",
            registration: confirmed,
            contextKey: ++formKey,
            catalog: formCatalog,
            initialGroup:
              groupDraft || confirmed.academic_group?.group_code || "",
            editingGroup: !!confirmed.academic_group,
            pendingPrevious: true,
            submitting: false,
          });
        }
        return;
      }
      if (active && !clientLaunch) return;
      const prior = confirmed;
      const old = view;
      draft = name;
      writingName = name;
      const request = start();
      pendingWrite = request;
      if (clientLaunch && review === "name" && prior.display_name === name) {
        pendingWrite = undefined;
        review = "group";
        emit({ ...old, submitting: true });
        try {
          await render(prior, request);
        } catch (error) {
          failed(error, request, prior);
        }
        return;
      }
      // A prepared form is presentation only. The canonical state remains
      // unchanged until the server confirms the previous write.
      const optimistic =
        clientLaunch &&
        formCatalog &&
        !prior.registration_complete &&
        (prior.next_step === "display_name" || review === "name");
      if (optimistic && formCatalog) {
        emit({
          kind: "group",
          registration: prior,
          contextKey: ++formKey,
          catalog: formCatalog,
          initialGroup: groupDraft || prior.academic_group?.group_code || "",
          editingGroup: Boolean(prior.academic_group),
          pendingPrevious: true,
          submitting: false,
        });
      } else {
        emit({ ...old, submitting: true, error: undefined });
      }
      try {
        const result = await api.save(
          prior.registration_session_id,
          { display_name: name },
          request.signal,
        );
        if (!current(request) || !check(result, prior)) return;
        pendingWrite = undefined;
        if (result.next_step === "display_name" || !result.display_name)
          throw new ApiFailure("invalid-response");
        if (optimistic && view.kind === "name" && review === "name") {
          adopt(result);
          active = undefined;
          return;
        }
        if (review === "name")
          review = result.academic_group ? "group" : undefined;
        await render(result, request);
      } catch (error) {
        if (current(request) && optimistic && !sessionFailure(error)) {
          active = undefined;
          emit({
            ...old,
            initialName: name,
            submitting: false,
            error: message(error),
          });
          return;
        }
        failed(error, request, prior);
      }
    },
    editGroup(group: string) {
      if (!stopped && confirmed && view.kind === "group" && !view.submitting)
        groupDraft = group;
    },
    async saveGroup(input: AcademicGroupInput) {
      if (
        stopped ||
        active ||
        !confirmed ||
        view.kind !== "group" ||
        (confirmed.next_step !== "academic_group" && review !== "group") ||
        !view.catalog?.institutions.some(
          (item) => item.id === input.institution_id,
        )
      )
        return;
      const prior = confirmed;
      const old = view;
      groupDraft = input.group_code;
      writingName = undefined;
      const request = start();
      pendingWrite = request;
      if (
        clientLaunch &&
        review === "group" &&
        prior.academic_group?.group_code === input.group_code &&
        prior.academic_group.institution_id === input.institution_id
      ) {
        review = "account";
        pendingWrite = undefined;
        if (!accountOperation && accountSnapshot && accountDocs) {
          active = undefined;
          emit({
            kind: "account",
            registration: prior,
            contextKey: ++formKey,
            account: accountSnapshot,
            documents: accountDocs,
            submitting: false,
          });
          return;
        }
        emit({
          kind: "account",
          registration: prior,
          contextKey: ++formKey,
          pendingPrevious: true,
          draftEntry: true,
          submitting: false,
        });
        try {
          await render(prior, request);
        } catch (error) {
          failed(error, request, prior);
        }
        return;
      }
      // The first LK form can accept local draft input while the group write
      // completes. Consents and submission remain locked until authorized.
      if (clientLaunch && !prior.registration_complete) {
        emit({
          kind: "account",
          registration: prior,
          contextKey: ++formKey,
          account: accountSnapshot,
          documents: accountDocs,
          pendingPrevious: true,
          draftEntry: true,
          submitting: false,
        });
      } else {
        emit({ ...old, submitting: true, issue: undefined });
      }
      try {
        const correcting = review === "group";
        const scope = { state: prior, signal: request.signal };
        const result = correcting
          ? await academic.saveGroup(scope, input, true)
          : await academic.saveGroup(scope, input);
        if (!current(request) || !check(result, prior, correcting)) return;
        pendingWrite = undefined;
        if (
          clientLaunch &&
          reviewingEarlierStep() &&
          (review === "group" || review === "name")
        ) {
          if (correcting) {
            accountOperation = undefined;
            forgetLaunch();
            reviewingConnection = false;
          }
          adopt(result);
          active = undefined;
          return;
        }
        if (correcting) {
          accountOperation = undefined;
          forgetLaunch();
          reviewingConnection = false;
          review =
            result.next_step === "bot_connection" ? "account" : undefined;
        }
        await render(result, request);
      } catch (error) {
        await recoverWrite(prior, request, error, "group", old);
      }
    },
    async saveAccount(input: AccountInput) {
      if (
        stopped ||
        active ||
        !confirmed ||
        view.kind !== "account" ||
        !accountSnapshot
      )
        return;
      const prior = confirmed;
      const old = view;
      const request = start();
      const scope = { state: prior, signal: request.signal };
      pendingWrite = request;
      if (clientLaunch) {
        writingName = undefined;
        reviewingConnection = false;
        forgetLaunch();
        review = undefined;
        loginDraft = undefined;
        savedInput = { login: input.login, password: input.password };
        emit({ kind: "completion", state: { kind: "install", saving: true } });
      } else emit({ ...old, submitting: true, issue: undefined });
      let committed = false;
      try {
        const operation = academic.beginAccount(scope, "save", accountSnapshot);
        accountOperation = operation;
        const recovered = await academic.saveAccount(
          scope,
          operation,
          input,
          (receipt) => {
            if (!current(request)) return;
            committed = true;
            accountSnapshot = receipt ?? accountSnapshot;
            // The authenticated PUT has committed. Issue the scoped link in
            // parallel with registration recovery, without waiting for two GETs.
            if (clientLaunch && current(request) && !review && !checkingBot) {
              emit({
                kind: "completion",
                state: { kind: "install", opening: pendingIntent === "open" },
              });
              if (openLink) prepareLaunch(prior);
            }
          },
        );
        if (!current(request) || !check(recovered.registration, prior)) return;
        accountOperation = undefined;
        pendingWrite = undefined;
        accountSnapshot = recovered.account;
        if (clientLaunch && review) {
          if (!adopt(recovered.registration)) return;
          active = undefined;
          if (view.kind === "account")
            emit({
              ...view,
              registration: recovered.registration,
              account: accountSnapshot,
              submitting: false,
            });
          return;
        }
        review = undefined;
        // A downstream chat or preparation read cannot undo a committed PUT.
        try {
          await render(recovered.registration, request);
        } catch (error) {
          failed(error, request, recovered.registration);
        }
      } catch (error) {
        if (
          current(request) &&
          committed &&
          clientLaunch &&
          error instanceof ApiFailure &&
          (error.kind === "network" ||
            error.kind === "offline" ||
            (error.status ?? 0) >= 500)
        ) {
          // A lost GET after an acknowledged PUT must not rotate a link
          // already displayed by Telegram, or replay the credential write.
          pendingWrite = undefined;
          accountOperation = undefined;
          if (review) {
            active = undefined;
            return;
          }
          try {
            await restore(prior, request);
          } catch (refreshError) {
            if (!current(request)) return;
            if (sessionFailure(refreshError) || checkingBot)
              return failed(refreshError, request, prior);
            active = undefined;
            if (pendingIntent === "open" && openPrepared()) return;
            cancelOpening();
            emit({
              kind: "completion",
              state: { kind: "install", openError: true },
            });
          }
          return;
        }
        if (current(request)) {
          loginDraft = input.login;
          savedInput = undefined;
          forgetLaunch();
        }
        await recoverWrite(prior, request, error, "account", old);
      }
    },
    async removeAccount() {
      if (
        stopped ||
        active ||
        !confirmed ||
        view.kind !== "account" ||
        !accountSnapshot
      )
        return;
      const prior = confirmed;
      const old = view;
      const request = start();
      const scope = { state: prior, signal: request.signal };
      emit({ ...old, submitting: true, issue: undefined });
      try {
        loginDraft = undefined;
        savedInput = undefined;
        forgetLaunch();
        const operation = academic.beginAccount(
          scope,
          "delete",
          accountSnapshot,
        );
        accountOperation = operation;
        const recovered = await academic.removeAccount(scope, operation);
        if (!current(request) || !check(recovered.registration, prior)) return;
        accountOperation = undefined;
        accountSnapshot = recovered.account;
        await render(recovered.registration, request, undefined, true);
      } catch (error) {
        await recoverWrite(prior, request, error, "account", old);
      }
    },
    async resolve(action: AcademicIssue["action"]) {
      if (action === "reauthenticate") {
        reset("Сессия недействительна. Откройте приложение заново.");
        return;
      }
      if (action !== "edit") await controller.resume();
    },
    async connectionIntent(intent: ConnectionIntent, queued = false) {
      if (stopped || !confirmed || view.kind !== "completion") return;
      cancelProbe();
      const prior = confirmed;
      const snapshot = connection;
      // Opening the chooser and confirming installation are separate gestures.
      // A late link must never open over a check or change its result.
      if (clientLaunch && (intent === "check" || intent === "confirm")) {
        cancelOpening();
        reviewingConnection = false;
      }
      if (
        clientLaunch &&
        (intent === "open" || intent === "check") &&
        active &&
        !view.busy
      ) {
        if (intent === "open" && openPrepared()) return;
        pendingIntent = intent;
        checkingBot = intent === "check";
        if (checkingBot) emit({ kind: "completion", state: preparingBot() });
        else waitForLink();
        return;
      }
      if (active) return;
      if (clientLaunch && intent === "open" && openPrepared()) return;
      if (
        clientLaunch &&
        intent === "open" &&
        snapshot &&
        (snapshot.action === "install" || snapshot.action === "await_bot")
      ) {
        if (!queued && openTimer !== undefined) return;
        const entry = prepareLaunch(prior);
        const ticket = ++opening;
        checkingBot = false;
        waitForLink();
        try {
          await entry.promise;
          if (
            ticket !== opening ||
            stopped ||
            entry !== launch ||
            confirmed !== prior
          )
            return;
          if (openPrepared()) return;
        } catch (error) {
          if (stopped || ticket !== opening || confirmed !== prior) return;
          if (sessionFailure(error)) return reset(message(error));
        }
        forgetLaunch();
        publishCompletion({ kind: "install", openError: true });
        return;
      }
      // A retry after a failed read always starts from canonical state.
      if (intent === "refresh" || !snapshot) {
        if (clientLaunch && intent === "check") {
          checkingBot = true;
          emit({ kind: "completion", state: preparingBot() });
        }
        if (clientLaunch && intent === "open") {
          pendingIntent = "open";
          waitForLink();
        }
        await controller.resume();
        return;
      }
      const request = start();
      if (clientLaunch && (intent === "check" || intent === "confirm")) {
        checkingBot = true;
        emit({ kind: "completion", state: preparingBot(), busy: true });
      } else
        emit({
          ...view,
          busy: true,
          state:
            view.state.kind === "install"
              ? { ...view.state, opening: true }
              : view.state,
        });
      try {
        const result = await executeConnectionIntent(
          createCompletionApi(client, context(prior)),
          snapshot,
          intent,
          request.signal,
          openLink,
        );
        if (!current(request)) return;
        if (clientLaunch && result.status !== "verified") {
          connection = result;
          if (result.action === "await_bot" && checkingBot)
            publishCompletion(preparingBot());
          else if (result.action === "install" && checkingBot) {
            checkingBot = false;
            publishCompletion({
              kind: "check-error",
              reason: "not-found",
              path: "install",
            });
          } else {
            forgetLaunch();
            publishCompletion(connectionView(result));
          }
          return;
        }
        const restored = await api.state(
          prior.registration_session_id,
          request.signal,
        );
        if (!current(request) || !check(restored, prior) || !adopt(restored))
          return;
        if (
          (clientLaunch && result.status === "verified") ||
          restored.next_step === "university_account" ||
          restored.access_scope === "product"
        ) {
          await render(restored, request);
          return;
        }
        connection = result;
        publishCompletion(
          connectionView(
            result,
            intent === "confirm" && result.status === "verified",
          ),
        );
      } catch (error) {
        if (!current(request)) return;
        if (sessionFailure(error)) {
          failed(error, request, prior);
          return;
        }
        connection = undefined;
        preparation = undefined;
        const failure = connectionFailure(error);
        if (failure.kind === "blocked" && failure.reason !== "session") {
          try {
            await restore(prior, request);
          } catch (recoveryError) {
            failed(recoveryError, request, prior);
          }
        } else publishCompletion(failure);
      }
    },
    async continueCompletion() {
      if (stopped || active || !confirmed || view.kind !== "completion") return;
      const prior = confirmed;
      const p = preparation;
      if (view.state.kind !== "preparing" || !p?.canComplete || p.admitted) {
        await controller.resume();
        return;
      }
      const request = start();
      try {
        const result = await createPreparationApi(
          client,
          context(prior),
          decodeState,
        ).complete(p, request.signal);
        if (!current(request) || !check(result, prior)) return;
        // One tap requests entry. Restore still requires fresh product admission.
        entered = true;
        await restore(result, request);
      } catch (error) {
        if (!current(request)) return;
        if (sessionFailure(error)) {
          failed(error, request, prior);
          return;
        }
        // Uncertain final commit: read canonical state, never repeat POST.
        try {
          await restore(prior, request);
        } catch (recoveryError) {
          failed(recoveryError, request, prior);
        }
      }
    },
    async enterApp() {
      if (
        stopped ||
        active ||
        !confirmed ||
        view.kind !== "completion" ||
        view.state.kind !== "ready"
      )
        return;
      entered = true;
      await controller.resume();
    },
    async logout() {
      if (stopped) return;
      const contextId = logoutContext ?? confirmed?.registration_session_id;
      if (!contextId) return;
      logoutContext = contextId;
      clearPrivate();
      accepted = false;
      clearTimeout(expiry);
      const request = start();
      emit({ kind: "loading" });
      try {
        await api.logout(contextId, request.signal);
        if (!current(request)) return;
        reset("Вы вышли. Откройте приложение заново.");
      } catch (error) {
        failed(error, request);
      }
    },
    async retry() {
      if (logoutContext) await controller.logout();
      else await controller.resume();
    },
    dispose() {
      stopped = true;
      invalidate();
      clearTimeout(expiry);
      clearPrivate();
      logoutContext = undefined;
      accepted = false;
    },
  };
  return controller;
}
