import type { components, paths } from "../../../shared/api/generated";
import { ApiFailure, type createApiClient } from "../../../shared/api/client";
import { createRegistrationApi } from "../api";
import type { AcademicRequest } from "./api";

type AccountPath = paths["/registration/university-account"];
type DocumentsPath = paths["/registration/university-account/consent"];
export type UniversityAccount =
  AccountPath["get"]["responses"][200]["content"]["application/json"];
export type ConsentDocuments =
  DocumentsPath["get"]["responses"][200]["content"]["application/json"];
export type SaveAccount =
  AccountPath["put"]["requestBody"]["content"]["application/json"];
type DeleteHeaders = AccountPath["delete"]["parameters"]["header"];
type Purpose = components["schemas"]["Purpose"];
type ConsentStatus = components["schemas"]["ConsentStatus"];
type Acceptance = SaveAccount["consents"][number];

const documentsRoute =
  "/registration/university-account/consent" satisfies keyof paths;
const purposes: readonly Purpose[] = [
  "university_account_storage",
  "university_account_access",
];
const digestPattern = /^[a-f0-9]{64}$/;
const uuidPattern = /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/;

function revisionValid(value: unknown): value is number {
  if (typeof value !== "number") return false;
  return Number.isSafeInteger(value) && value >= 0;
}

function isConsentStatus(value: unknown): value is ConsentStatus {
  return value === "required" || value === "accepted" || value === "withdrawn";
}

function record(value: unknown): Record<string, unknown> {
  if (!value || typeof value !== "object" || Array.isArray(value)) {
    throw new Error("Invalid account response");
  }
  return value as Record<string, unknown>;
}

function decodeDocuments(value: unknown): ConsentDocuments {
  const { documents } = record(value);
  if (!Array.isArray(documents) || documents.length !== 2) {
    throw new Error("Invalid consent documents");
  }
  const seen = new Set<Purpose>();
  const result: ConsentDocuments["documents"] = [];
  for (const raw of documents as unknown[]) {
    const { purpose, version, document_sha256, text, synthetic } = record(raw);
    if (
      (purpose !== "university_account_storage" &&
        purpose !== "university_account_access") ||
      seen.has(purpose) ||
      typeof version !== "string" ||
      !version.length ||
      version.length > 64 ||
      typeof document_sha256 !== "string" ||
      !digestPattern.test(document_sha256) ||
      typeof text !== "string" ||
      !text.trim() ||
      synthetic !== (import.meta.env.MODE !== "production")
    ) {
      throw new Error("Invalid consent document");
    }
    seen.add(purpose);
    result.push({ purpose, version, document_sha256, text, synthetic });
  }
  return { documents: result };
}

function decodeAccount(value: unknown): UniversityAccount {
  const item = record(value);
  const {
    credentials_status,
    verification_status,
    revision,
    storage_consent_status,
    access_consent_status,
  } = item;
  if (
    Object.keys(item).length !== 5 ||
    (credentials_status !== "saved" && credentials_status !== "not_saved") ||
    (verification_status !== "verified" &&
      verification_status !== "not_verified") ||
    !revisionValid(revision) ||
    !isConsentStatus(storage_consent_status) ||
    !isConsentStatus(access_consent_status) ||
    (credentials_status === "saved" && revision === 0) ||
    (credentials_status === "not_saved" &&
      (storage_consent_status === "accepted" ||
        access_consent_status === "accepted")) ||
    (verification_status === "verified" &&
      (credentials_status !== "saved" ||
        storage_consent_status !== "accepted" ||
        access_consent_status !== "accepted"))
  ) {
    throw new Error("Invalid university account");
  }
  return {
    credentials_status,
    verification_status,
    revision,
    storage_consent_status,
    access_consent_status,
  };
}

// UI must pass separate affirmative choices for the exact displayed documents.
// No implicit consent from an existing saved account or the other checkbox.
export function makeConsentAcceptances(
  documents: ConsentDocuments,
  choices: Readonly<Record<Purpose, boolean>>,
): SaveAccount["consents"] {
  const current = decodeDocuments(documents);
  return current.documents.map((doc) => {
    if (choices[doc.purpose] !== true) {
      throw new ApiFailure("http", 422);
    }
    return {
      purpose: doc.purpose,
      version: doc.version,
      document_sha256: doc.document_sha256,
      accepted: true,
    };
  });
}

function copyConsents(input: SaveAccount["consents"]): Acceptance[] {
  if (
    input.length !== 2 ||
    !purposes.every(
      (purpose) =>
        input.filter((entry) => entry.purpose === purpose).length === 1,
    )
  ) {
    throw new ApiFailure("http", 422);
  }
  return input.map((entry) => {
    if (
      entry.accepted !== true ||
      !entry.version.length ||
      entry.version.length > 64 ||
      !digestPattern.test(entry.document_sha256)
    ) {
      throw new ApiFailure("http", 422);
    }
    return {
      purpose: entry.purpose,
      version: entry.version,
      document_sha256: entry.document_sha256,
      accepted: true,
    };
  });
}

export type AccountAction = "save" | "delete";

// Only non-secret metadata. The host may retain this in memory for explicit
// reconciliation. Never retain a credential payload or a closure for replay.
export interface AccountOperation {
  readonly action: AccountAction;
  readonly operation_id: string;
  readonly expected_revision: number;
  readonly userId: string;
  readonly sessionId: string;
  readonly groupId: string;
}

export type UniversityAccountFailure =
  | "discard"
  | "reauthenticate"
  | "consent-required"
  | "revision-conflict"
  | "operation-conflict"
  | "step-conflict"
  | "invalid-request"
  | "blocked"
  | "unavailable"
  | "network"
  | "unexpected";

export function classifyUniversityAccountFailure(
  error: unknown,
): UniversityAccountFailure {
  if (!(error instanceof ApiFailure)) return "unexpected";
  if (error.kind === "aborted") return "discard";
  if (error.kind === "offline" || error.kind === "network") return "network";
  if (error.kind === "invalid-response") return "reauthenticate";
  const code = error.serverError?.code;
  if (error.status === 401) return "reauthenticate";
  if (error.status === 409) {
    if (code === "university_account_revision_conflict") {
      return "revision-conflict";
    }
    if (code === "operation_id_conflict") return "operation-conflict";
    if (code === "registration_step_conflict") return "step-conflict";
    return "reauthenticate";
  }
  if (error.status === 403 && code === "university_consent_required") {
    return "consent-required";
  }
  if (error.status === 403 || code === "registration_disabled") {
    return "blocked";
  }
  if (error.status === 413 || error.status === 415 || error.status === 422) {
    return "invalid-request";
  }
  if (error.status === 503) return "unavailable";
  return "unexpected";
}

function assertScope(request: AcademicRequest) {
  if (request.signal.aborted) throw new ApiFailure("aborted");
  const expires = Date.parse(request.state.session_expires_at);
  if (!Number.isFinite(expires) || expires <= Date.now()) {
    throw new ApiFailure("http", 401);
  }
  if (
    !request.state.academic_group ||
    (request.state.next_step !== "university_account" &&
      request.state.next_step !== "bot_connection" &&
      request.state.next_step !== "preparation" &&
      request.state.next_step !== "completed")
  ) {
    throw new ApiFailure("http", 409);
  }
  return request.state.academic_group.id;
}

export function createUniversityAccountApi(
  client: ReturnType<typeof createApiClient>,
  newId: () => string = () => crypto.randomUUID(),
) {
  const registration = createRegistrationApi(client);
  let generation = 0;

  async function current<T>(
    request: AcademicRequest,
    run: (assertCurrent: () => void) => Promise<T>,
  ): Promise<T> {
    const own = ++generation;
    const assertCurrent = () => {
      if (own !== generation || request.signal.aborted) {
        throw new ApiFailure("aborted");
      }
      assertScope(request);
    };
    assertCurrent();
    try {
      const result = await run(assertCurrent);
      assertCurrent();
      return result;
    } catch (error) {
      assertCurrent();
      throw error;
    }
  }

  const headers = (request: AcademicRequest) => ({
    "X-Registration-Session-ID": request.state.registration_session_id,
  });

  const readAccount = (request: AcademicRequest, saveId?: string) =>
    client.request({
      path: "/registration/university-account" satisfies keyof paths,
      headers: {
        ...headers(request),
        ...(saveId ? { "X-Operation-ID": saveId } : {}),
      },
      signal: request.signal,
      decode: decodeAccount,
    });

  const readDocuments = (request: AcademicRequest) =>
    client.request({
      path: documentsRoute,
      headers: headers(request),
      signal: request.signal,
      decode: decodeDocuments,
    });

  function checkOperation(
    request: AcademicRequest,
    operation: AccountOperation,
    action: AccountAction,
  ) {
    const groupId = assertScope(request);
    if (
      operation.userId !== request.state.user_id ||
      operation.sessionId !== request.state.registration_session_id ||
      operation.groupId !== groupId
    ) {
      throw new ApiFailure("http", 409);
    }
    if (
      operation.action !== action ||
      !revisionValid(operation.expected_revision) ||
      !uuidPattern.test(operation.operation_id)
    ) {
      throw new ApiFailure("http", 422);
    }
  }

  function checkRevision(
    result: UniversityAccount,
    operation: AccountOperation,
  ) {
    if (
      result.revision < operation.expected_revision ||
      (result.revision === operation.expected_revision &&
        (operation.action === "save" || result.credentials_status === "saved"))
    ) {
      throw new ApiFailure("invalid-response");
    }
    // A replay can return a later state, including deleted credentials.
    // Never claim that this operation verified the LK or owns that revision.
    return result;
  }

  return {
    begin(
      request: AcademicRequest,
      action: AccountAction,
      account: UniversityAccount,
    ): AccountOperation {
      const groupId = assertScope(request);
      const operation_id = newId();
      if (!revisionValid(account.revision) || !uuidPattern.test(operation_id)) {
        throw new ApiFailure("http", 422);
      }
      return Object.freeze({
        action,
        operation_id,
        expected_revision: account.revision,
        userId: request.state.user_id,
        sessionId: request.state.registration_session_id,
        groupId,
      });
    },
    documents(request: AcademicRequest) {
      return current(request, () => readDocuments(request));
    },
    form(request: AcademicRequest) {
      return current(request, async () => {
        const [account, documents] = await Promise.all([
          readAccount(request),
          readDocuments(request),
        ]);
        return { account, documents };
      });
    },
    state(request: AcademicRequest) {
      return current(request, () => readAccount(request));
    },
    save(
      request: AcademicRequest,
      operation: AccountOperation,
      input: Pick<SaveAccount, "login" | "password" | "consents">,
    ) {
      return current(request, async () => {
        checkOperation(request, operation, "save");
        const result = await client.request({
          path: "/registration/university-account" satisfies keyof paths,
          method: "PUT",
          headers: headers(request),
          signal: request.signal,
          body: {
            login: input.login,
            password: input.password,
            consents: copyConsents(input.consents),
            expected_revision: operation.expected_revision,
            operation_id: operation.operation_id,
          } satisfies SaveAccount,
          decode: decodeAccount,
        });
        return checkRevision(result, operation);
      });
    },
    remove(request: AcademicRequest, operation: AccountOperation) {
      return current(request, async () => {
        checkOperation(request, operation, "delete");
        const result = await client.request({
          path: "/registration/university-account" satisfies keyof paths,
          method: "DELETE",
          headers: {
            ...headers(request),
            "If-Match": '"' + operation.expected_revision + '"',
            "X-Operation-ID": operation.operation_id,
          } satisfies DeleteHeaders,
          signal: request.signal,
          decode: decodeAccount,
        });
        return checkRevision(result, operation);
      });
    },
    recover(
      request: AcademicRequest,
      operation: AccountOperation,
      receipt?: UniversityAccount,
      verifySave = false,
    ) {
      return current(request, async (assertCurrent) => {
        checkOperation(request, operation, operation.action);
        const saveId =
          verifySave && operation.action === "save"
            ? operation.operation_id
            : undefined;
        const account = receipt ?? (await readAccount(request, saveId));
        if (saveId && account.revision !== operation.expected_revision + 1)
          throw new ApiFailure("invalid-response");
        assertCurrent();
        const restored = await registration.state(
          request.state.registration_session_id,
          request.signal,
        );
        if (
          restored.user_id !== operation.userId ||
          restored.registration_session_id !== operation.sessionId ||
          restored.academic_group?.id !== operation.groupId
        ) {
          throw new ApiFailure("http", 409);
        }
        assertScope({ state: restored, signal: request.signal });
        if (account.revision < operation.expected_revision) {
          throw new ApiFailure("invalid-response");
        }
        // An unscoped GET without a save ID is only a snapshot. An unchanged revision is
        // only a snapshot: a cancelled write may still be in flight.
        const revisionChanged = account.revision > operation.expected_revision;
        return { account, registration: restored, revisionChanged };
      });
    },
    invalidate() {
      generation++;
    },
  };
}
