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
      value.next_step !== "academic_group") ||
    (value.next_step === "academic_group" && value.display_name === null) ||
    (value.next_step === "display_name" && value.display_name !== null) ||
    !("registration_complete" in value) ||
    value.registration_complete !== false ||
    !("access_scope" in value) ||
    value.access_scope !== "registration" ||
    !("session_expires_at" in value) ||
    typeof value.session_expires_at !== "string" ||
    !Number.isFinite(Date.parse(value.session_expires_at))
  )
    throw new Error("Invalid registration state");
  return {
    user_id: value.user_id,
    registration_session_id: value.registration_session_id,
    display_name: value.display_name,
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
    authenticate: (body: AuthBody, signal: AbortSignal) =>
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
