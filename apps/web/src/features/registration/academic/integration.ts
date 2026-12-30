import { ApiFailure, type createApiClient } from "../../../shared/api/client";
import {
  classifyAcademicFailure,
  createAcademicGroupApi,
  type AcademicGroupInput,
  type AcademicRequest,
  type InstitutionCatalog,
} from "./api";
import {
  classifyUniversityAccountFailure,
  createUniversityAccountApi,
  type AccountOperation,
  type SaveAccount,
  type UniversityAccount,
} from "./universityAccountApi";

// Feature operations only: the host controller owns the verified state,
// navigation, abort signals, reauthentication and the lifetime of this adapter.
export function createAcademicIntegration(
  client: ReturnType<typeof createApiClient>,
  newId?: () => string,
  useConfirmedState = false,
) {
  const group = createAcademicGroupApi(client);
  const account = createUniversityAccountApi(client, newId);
  let generation = 0;
  // Non-secret catalog only, scoped to this verified session and in memory.
  let cachedCatalog:
    | { owner: string; expires: number; value: InstitutionCatalog }
    | undefined;

  async function current<T>(
    request: AcademicRequest,
    run: (check: () => void) => Promise<T>,
  ): Promise<T> {
    const own = ++generation;
    const check = () => {
      if (own !== generation || request.signal.aborted) {
        throw new ApiFailure("aborted");
      }
    };
    check();
    try {
      const result = await run(check);
      check();
      return result;
    } catch (error) {
      check();
      throw error;
    }
  }

  // The catalog and consent document reads share one form deadline.
  // Keep the host signal independent so a timeout can show an actionable retry.
  async function loadForm<T>(
    request: AcademicRequest,
    read: (scope: AcademicRequest) => Promise<T>,
  ) {
    const controller = new AbortController();
    const abort = () => controller.abort();
    request.signal.addEventListener("abort", abort, { once: true });
    const timer = setTimeout(abort, 6000);
    try {
      return await read({ ...request, signal: controller.signal });
    } catch (error) {
      if (controller.signal.aborted && !request.signal.aborted)
        throw new ApiFailure("network");
      throw error;
    } finally {
      clearTimeout(timer);
      request.signal.removeEventListener("abort", abort);
      abort();
    }
  }

  return {
    loadGroup(request: AcademicRequest, review = false) {
      return current(request, async (check) => {
        const registration = useConfirmedState
          ? request.state
          : await group.restore(request);
        check();
        if (registration.next_step !== "academic_group" && !review) {
          return { registration, catalog: undefined };
        }
        const owner =
          registration.user_id + ":" + registration.registration_session_id;
        if (
          useConfirmedState &&
          cachedCatalog?.owner === owner &&
          Date.now() < cachedCatalog.expires &&
          Date.parse(registration.session_expires_at) > Date.now()
        ) {
          return { registration, catalog: cachedCatalog.value };
        }
        const scope = { ...request, state: registration };
        const catalog = useConfirmedState
          ? await loadForm(scope, group.institutions)
          : await group.institutions(scope);
        check();
        if (useConfirmedState) {
          cachedCatalog = {
            owner,
            expires: Math.min(
              Date.now() + 300_000,
              Date.parse(registration.session_expires_at),
            ),
            value: catalog,
          };
        }
        return { registration, catalog };
      });
    },
    saveGroup(
      request: AcademicRequest,
      input: AcademicGroupInput,
      allowGroupChange = false,
    ) {
      return current(request, () =>
        group.save(request, input, allowGroupChange),
      );
    },
    loadAccount(request: AcademicRequest) {
      return current(request, async (check) => {
        const registration = useConfirmedState
          ? request.state
          : await group.restore(request);
        check();
        const scoped = { ...request, state: registration };
        if (useConfirmedState) {
          const form = await loadForm(scoped, account.form);
          check();
          return { registration, ...form };
        }
        const status = await account.state(scoped);
        check();
        const documents = await account.documents(scoped);
        return { registration, account: status, documents };
      });
    },
    beginAccount: account.begin,
    saveAccount(
      request: AcademicRequest,
      operation: AccountOperation,
      input: Pick<SaveAccount, "login" | "password" | "consents">,
      onStored?: (receipt: UniversityAccount) => void,
    ) {
      return current(request, async (check) => {
        const saved = await account.save(request, operation, input);
        check();
        if (
          useConfirmedState &&
          saved.credentials_status === "saved" &&
          saved.storage_consent_status === "accepted" &&
          saved.access_consent_status === "accepted" &&
          saved.revision === operation.expected_revision + 1
        )
          onStored?.(saved);
        return account.recover(
          request,
          operation,
          useConfirmedState ? saved : undefined,
        );
      });
    },
    removeAccount(request: AcademicRequest, operation: AccountOperation) {
      return current(request, async (check) => {
        await account.remove(request, operation);
        check();
        return account.recover(request, operation);
      });
    },
    recoverAccount(
      request: AcademicRequest,
      operation: AccountOperation,
      verifySave = false,
    ) {
      return current(request, () =>
        account.recover(request, operation, undefined, verifySave),
      );
    },
    invalidate() {
      generation++;
      group.invalidate();
      account.invalidate();
    },
  };
}

export type IssueAction = "edit" | "reload" | "recover" | "reauthenticate";
export interface AcademicIssue {
  message: string;
  action: IssueAction;
  field?: "group" | "credentials";
}

const sessionIssue: AcademicIssue = {
  message: "Сессия недействительна. Откройте приложение заново.",
  action: "reauthenticate",
};

function temporaryIssue(write: boolean): AcademicIssue {
  return {
    message: write
      ? "Результат сохранения пока не получен. Проверьте подключение и повторите проверку."
      : "Не удалось загрузить данные. Проверьте сеть и повторите.",
    action: write ? "recover" : "reload",
  };
}

export function groupIssue(
  error: unknown,
  write: boolean,
): AcademicIssue | undefined {
  switch (classifyAcademicFailure(error)) {
    case "discard":
      return undefined;
    case "reauthenticate":
      return sessionIssue;
    case "invalid-group":
      return {
        message: "Проверьте официальный код группы в личном кабинете.",
        action: "edit",
        field: "group",
      };
    case "invalid-institution":
      return { message: "Вуз недоступен. Обновите список.", action: "reload" };
    case "invalid-request":
      return { message: "Проверьте введённые данные.", action: "edit" };
    case "restore-state":
      return {
        message: "Группа изменилась. Проверьте выбор ещё раз.",
        action: "recover",
      };
    case "group-unavailable":
      return {
        message: "Эта группа недоступна. Проверьте код группы.",
        action: "edit",
        field: "group",
      };
    case "blocked":
      return { message: "Регистрация временно недоступна.", action: "reload" };
    default:
      return temporaryIssue(write);
  }
}

export function accountIssue(
  error: unknown,
  write: boolean,
): AcademicIssue | undefined {
  switch (classifyUniversityAccountFailure(error)) {
    case "discard":
      return undefined;
    case "reauthenticate":
      return sessionIssue;
    case "consent-required":
      return {
        message: "Документы согласий обновились. Прочитайте их заново.",
        action: "reload",
      };
    case "revision-conflict":
    case "operation-conflict":
    case "step-conflict":
      return {
        message: "Данные изменились. Проверьте их ещё раз.",
        action: "recover",
      };
    case "invalid-request":
      return {
        message: "Проверьте логин, пароль и согласия. Введите пароль заново.",
        action: "edit",
      };
    case "blocked":
      return { message: "Регистрация временно недоступна.", action: "reload" };
    default:
      return temporaryIssue(write);
  }
}
