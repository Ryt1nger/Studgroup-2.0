import { ApiFailure, type createApiClient } from "../../../shared/api/client";
import {
  classifyAcademicFailure,
  createAcademicGroupApi,
  type AcademicGroupInput,
  type AcademicRequest,
} from "./api";
import {
  classifyUniversityAccountFailure,
  createUniversityAccountApi,
  type AccountOperation,
  type SaveAccount,
} from "./universityAccountApi";

// Feature operations only: the host controller owns the verified state,
// navigation, abort signals, reauthentication and the lifetime of this adapter.
export function createAcademicIntegration(
  client: ReturnType<typeof createApiClient>,
  newId?: () => string,
) {
  const group = createAcademicGroupApi(client);
  const account = createUniversityAccountApi(client, newId);
  let generation = 0;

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

  return {
    loadGroup(request: AcademicRequest, review = false) {
      return current(request, async (check) => {
        const registration = await group.restore(request);
        check();
        const catalog =
          registration.next_step === "academic_group" || review
            ? await group.institutions({ ...request, state: registration })
            : undefined;
        return { registration, catalog };
      });
    },
    saveGroup(
      request: AcademicRequest,
      input: AcademicGroupInput,
      allowGroupChange = false,
    ) {
      return current(request, () => group.save(request, input, allowGroupChange));
    },
    loadAccount(request: AcademicRequest) {
      return current(request, async (check) => {
        const registration = await group.restore(request);
        check();
        const scoped = { ...request, state: registration };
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
    ) {
      return current(request, async (check) => {
        await account.save(request, operation, input);
        check();
        return account.recover(request, operation);
      });
    },
    removeAccount(request: AcademicRequest, operation: AccountOperation) {
      return current(request, async (check) => {
        await account.remove(request, operation);
        check();
        return account.recover(request, operation);
      });
    },
    recoverAccount(request: AcademicRequest, operation: AccountOperation) {
      return current(request, () => account.recover(request, operation));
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
  field?: "group";
}

const sessionIssue: AcademicIssue = {
  message: "Сессия недействительна. Откройте приложение заново.",
  action: "reauthenticate",
};

function temporaryIssue(write: boolean): AcademicIssue {
  return {
    message: write
      ? "Результат сохранения неизвестен. Сначала восстановите состояние."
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
        message: "Выбор группы уже изменился. Восстановите состояние.",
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
        message: "Состояние аккаунта изменилось. Восстановите данные.",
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
