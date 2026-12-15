import type { paths } from "../../../shared/api/generated";
import { ApiFailure, type createApiClient } from "../../../shared/api/client";
import {
  createRegistrationApi,
  decodeState,
  type RegistrationState,
} from "../api";

type CatalogPath = paths["/registration/institutions"]["get"];
type SavePath = paths["/registration/academic-group"]["put"];
export type InstitutionCatalog =
  CatalogPath["responses"][200]["content"]["application/json"];
export type AcademicGroupInput =
  SavePath["requestBody"]["content"]["application/json"];

// The shared controller remains the owner of the verified session and its
// lifetime. No cookie, context, draft or registration state is cached here.
export interface AcademicRequest {
  state: RegistrationState;
  signal: AbortSignal;
}

function decodeCatalog(value: unknown): InstitutionCatalog {
  if (
    !value ||
    typeof value !== "object" ||
    !("institutions" in value) ||
    !Array.isArray(value.institutions)
  ) {
    throw new Error("Invalid institution catalog");
  }
  const ids = new Set<string>();
  const institutions: InstitutionCatalog["institutions"] = [];
  for (const item of value.institutions as unknown[]) {
    if (
      !item ||
      typeof item !== "object" ||
      !("id" in item) ||
      typeof item.id !== "string" ||
      !/^[a-z0-9][a-z0-9_-]{0,31}$/.test(item.id) ||
      !("name" in item) ||
      typeof item.name !== "string" ||
      !item.name.trim() ||
      Array.from(item.name).length > 160 ||
      ids.has(item.id)
    ) {
      throw new Error("Invalid institution");
    }
    ids.add(item.id);
    institutions.push({ id: item.id, name: item.name });
  }
  return { institutions };
}

function checkState(
  result: RegistrationState,
  prior: RegistrationState,
  allowGroupChange = false,
) {
  if (
    result.user_id !== prior.user_id ||
    result.registration_session_id !== prior.registration_session_id
  ) {
    throw new ApiFailure("http", 409);
  }
  if (Date.parse(result.session_expires_at) <= Date.now()) {
    throw new ApiFailure("http", 401);
  }
  const old = prior.academic_group;
  const group = result.academic_group;
  if (
    (old &&
      !allowGroupChange &&
      (!group ||
        old.id !== group.id ||
        old.institution_id !== group.institution_id ||
        old.group_code !== group.group_code)) ||
    (prior.next_step !== "display_name" && result.next_step === "display_name")
  ) {
    throw new ApiFailure("invalid-response");
  }
  return result;
}

export type AcademicFailure =
  | "discard"
  | "reauthenticate"
  | "invalid-group"
  | "invalid-institution"
  | "invalid-request"
  | "restore-state"
  | "group-unavailable"
  | "blocked"
  | "unavailable"
  | "network"
  | "unexpected";

// Fixed categories for UI; do not display or log arbitrary server messages.
export function classifyAcademicFailure(error: unknown): AcademicFailure {
  if (!(error instanceof ApiFailure)) return "unexpected";
  if (error.kind === "aborted") return "discard";
  if (error.kind === "offline" || error.kind === "network") return "network";
  if (error.kind === "invalid-response") return "reauthenticate";
  const code = error.serverError?.code;
  if (error.status === 401) return "reauthenticate";
  if (error.status === 409) {
    if (code === "registration_step_conflict") return "restore-state";
    if (code === "academic_group_unavailable") return "group-unavailable";
    // Unknown or context mismatch: never keep showing the previous session.
    return "reauthenticate";
  }
  if (error.status === 422) {
    if (code === "academic_group_code_invalid") return "invalid-group";
    if (code === "institution_not_supported") return "invalid-institution";
    return "invalid-request";
  }
  if (error.status === 413 || error.status === 415) return "invalid-request";
  if (error.status === 403 || code === "registration_disabled") {
    return "blocked";
  }
  if (error.status === 503) return "unavailable";
  return "unexpected";
}

export function createAcademicGroupApi(
  client: ReturnType<typeof createApiClient>,
) {
  const registration = createRegistrationApi(client);
  let generation = 0;

  // One latest operation per adapter. The host supplies its existing abort
  // signal and invalidates on session replacement/disposal. Aborting a write
  // does not imply server rollback; recover through the canonical state route.
  async function current<T>(
    request: AcademicRequest,
    run: () => Promise<T>,
  ): Promise<T> {
    const own = ++generation;
    const assertCurrent = () => {
      if (request.signal.aborted || own !== generation) {
        throw new ApiFailure("aborted");
      }
      if (Date.parse(request.state.session_expires_at) <= Date.now()) {
        throw new ApiFailure("http", 401);
      }
    };
    assertCurrent();
    try {
      const result = await run();
      assertCurrent();
      return result;
    } catch (error) {
      assertCurrent();
      throw error;
    }
  }

  return {
    institutions(request: AcademicRequest) {
      return current(request, () =>
        client.request({
          path: "/registration/institutions" satisfies keyof paths,
          headers: {
            "X-Registration-Session-ID": request.state.registration_session_id,
          },
          signal: request.signal,
          decode: decodeCatalog,
        }),
      );
    },
    save(
      request: AcademicRequest,
      input: AcademicGroupInput,
      allowGroupChange = false,
    ) {
      return current(request, async () => {
        const result = await client.request({
          path: "/registration/academic-group" satisfies keyof paths,
          method: "PUT",
          headers: {
            "X-Registration-Session-ID": request.state.registration_session_id,
          },
          body: {
            institution_id: input.institution_id,
            group_code: input.group_code,
          } satisfies AcademicGroupInput,
          signal: request.signal,
          decode: decodeState,
        });
        checkState(result, request.state, allowGroupChange);
        if (
          (result.next_step !== "university_account" &&
            result.next_step !== "bot_connection") ||
          result.academic_group?.institution_id !== input.institution_id
        ) {
          throw new ApiFailure("invalid-response");
        }
        // Canonical group code is server-owned. Never normalize or infer
        // membership, account verification or access on the client.
        return result;
      });
    },
    restore(request: AcademicRequest) {
      return current(request, async () => {
        const state = await registration.state(
          request.state.registration_session_id,
          request.signal,
        );
        return checkState(state, request.state);
      });
    },
    invalidate() {
      generation++;
    },
  };
}
