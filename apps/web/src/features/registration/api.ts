import type { components, paths } from "../../shared/api/generated";
import type { createApiClient } from "../../shared/api/client";

export type RegistrationState =
  components["schemas"]["RegistrationStateResponse"];
type AuthBody =
  paths["/auth/telegram"]["post"]["requestBody"]["content"]["application/json"];
type ProfileBody =
  paths["/registration/profile"]["put"]["requestBody"]["content"]["application/json"];
type LogoutResponse = components["schemas"]["HealthResponse"];

const uuid = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

function decodeGroup(value: unknown): RegistrationState["academic_group"] {
  if (value === null) return null;
  if (
    !value ||
    typeof value !== "object" ||
    !("id" in value) ||
    typeof value.id !== "string" ||
    !uuid.test(value.id) ||
    !("institution_id" in value) ||
    typeof value.institution_id !== "string" ||
    !/^[a-z0-9][a-z0-9_-]{0,31}$/.test(value.institution_id) ||
    !("group_code" in value) ||
    typeof value.group_code !== "string" ||
    Array.from(value.group_code).length < 1 ||
    Array.from(value.group_code).length > 64
  )
    throw new Error("Invalid academic group");
  return {
    id: value.id,
    institution_id: value.institution_id,
    group_code: value.group_code,
  };
}

export function decodeState(value: unknown): RegistrationState {
  if (
    !value ||
    typeof value !== "object" ||
    !("user_id" in value) ||
    typeof value.user_id !== "string" ||
    !uuid.test(value.user_id) ||
    !("registration_session_id" in value) ||
    typeof value.registration_session_id !== "string" ||
    !uuid.test(value.registration_session_id) ||
    !("display_name" in value) ||
    !(
      value.display_name === null ||
      (typeof value.display_name === "string" &&
        Array.from(value.display_name).length >= 1 &&
        Array.from(value.display_name).length <= 80)
    ) ||
    !("next_step" in value) ||
    (value.next_step !== "display_name" &&
      value.next_step !== "academic_group" &&
      value.next_step !== "university_account" &&
      value.next_step !== "bot_connection" &&
      value.next_step !== "preparation" &&
      value.next_step !== "completed") ||
    (value.next_step !== "display_name" && value.display_name === null) ||
    !("academic_group" in value) ||
    (value.next_step === "display_name" && value.display_name !== null) ||
    !("registration_complete" in value) ||
    typeof value.registration_complete !== "boolean" ||
    value.registration_complete !== (value.next_step === "completed") ||
    !("access_scope" in value) ||
    (value.access_scope !== "registration" &&
      value.access_scope !== "product") ||
    (value.access_scope === "product" && !value.registration_complete) ||
    !("session_expires_at" in value) ||
    typeof value.session_expires_at !== "string" ||
    !Number.isFinite(Date.parse(value.session_expires_at))
  )
    throw new Error("Invalid registration state");
  const group = decodeGroup(value.academic_group);
  if (
    (value.next_step === "university_account" ||
      value.next_step === "bot_connection" ||
      value.next_step === "preparation" ||
      value.next_step === "completed") !==
    (group !== null)
  )
    throw new Error("Invalid group progress");
  return {
    user_id: value.user_id,
    registration_session_id: value.registration_session_id,
    display_name: value.display_name,
    academic_group: group,
    next_step: value.next_step,
    registration_complete: value.registration_complete,
    access_scope: value.access_scope,
    session_expires_at: value.session_expires_at,
  };
}

function decodeLogout(value: unknown): LogoutResponse {
  if (
    !value ||
    typeof value !== "object" ||
    !("status" in value) ||
    value.status !== "ok"
  )
    throw new Error("Invalid logout response");
  return { status: "ok" };
}

export function createRegistrationApi(
  client: ReturnType<typeof createApiClient>,
) {
  const headers = (context: string) => ({
    "X-Registration-Session-ID": context,
  });
  return {
    authenticate: (
      body: AuthBody | { init_data: string },
      signal: AbortSignal,
    ) =>
      client.request({
        path: "/auth/telegram" satisfies keyof paths,
        method: "POST",
        body,
        signal,
        decode: decodeState,
      }),
    state: (context: string, signal: AbortSignal) =>
      client.request({
        path: "/registration/state" satisfies keyof paths,
        headers: headers(context),
        signal,
        decode: decodeState,
      }),
    save: (context: string, body: ProfileBody, signal: AbortSignal) =>
      client.request({
        path: "/registration/profile" satisfies keyof paths,
        method: "PUT",
        headers: headers(context),
        body,
        signal,
        decode: decodeState,
      }),
    logout: (context: string, signal: AbortSignal) =>
      client.request({
        path: "/auth/session" satisfies keyof paths,
        method: "DELETE",
        headers: headers(context),
        signal,
        decode: decodeLogout,
      }),
  };
}
