import type { createApiClient } from "../../../shared/api/client";
import type { components, paths } from "../../../shared/api/generated";

export type ConnectionState = components["schemas"]["ConnectionStateResponse"];
type AttemptIssued = components["schemas"]["AttemptIssuedResponse"];
type ConfirmBody = components["schemas"]["ConfirmRequest"];
type EmptyBody = components["schemas"]["EmptyRequest"];

const root = "/registration/telegram-connection" satisfies keyof paths;
const attempt = `${root}/attempt` satisfies keyof paths;
const confirm = `${root}/confirm` satisfies keyof paths;
const verify = `${root}/verify` satisfies keyof paths;
const uuid = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;
const modes = ["install", "verify"] as const;
const actions = [
  "install",
  "wait_for_installer",
  "await_bot",
  "confirm",
  "recover",
  "verify",
  "none",
] as const;
const statuses = [
  "not_started",
  "awaiting_bot",
  "candidate_ready",
  "pending",
  "verified",
  "expired",
  "bot_missing",
  "insufficient_permissions",
  "not_member",
  "connection_lost",
  "observation_stale",
] as const;

function record(value: unknown): Record<string, unknown> {
  if (!value || typeof value !== "object" || Array.isArray(value))
    throw new Error("Invalid connection response");
  return value as Record<string, unknown>;
}

function oneOf<T extends string>(v: unknown, items: readonly T[]): v is T {
  return typeof v === "string" && items.some((item) => item === v);
}

function timestamp(value: unknown): value is string {
  return typeof value === "string" && Number.isFinite(Date.parse(value));
}

function nullableTime(value: unknown): value is string | null {
  return value === null || timestamp(value);
}

function allowedCombination(
  mode: ConnectionState["mode"],
  status: ConnectionState["status"],
  action: ConnectionState["action"],
): boolean {
  switch (status) {
    case "not_started":
      return mode === "install"
        ? action === "install"
        : action === "verify" || action === "wait_for_installer";
    case "awaiting_bot":
      return mode === "install" && action === "await_bot";
    case "candidate_ready":
      return mode === "install" && action === "confirm";
    case "pending":
      return mode === "install"
        ? action === "recover"
        : action === "verify" || action === "wait_for_installer";
    case "verified":
      return mode === "verify" && action === "none";
    case "expired":
      return mode === "install" && action === "install";
    default:
      return mode === "verify" && action === "verify";
  }
}

export function decodeConnection(
  value: unknown,
  groupId: string,
): ConnectionState {
  const data = record(value);
  if (
    typeof data.group_id !== "string" ||
    !uuid.test(data.group_id) ||
    data.group_id !== groupId ||
    data.registration_complete !== false ||
    data.access_scope !== "registration" ||
    !oneOf(data.mode, modes) ||
    !oneOf(data.status, statuses) ||
    !oneOf(data.action, actions) ||
    !allowedCombination(data.mode, data.status, data.action) ||
    !nullableTime(data.attempt_expires_at) ||
    !nullableTime(data.verified_at) ||
    (data.status === "verified") !== (data.verified_at !== null)
  )
    throw new Error("Invalid connection response");
  let candidate: ConnectionState["candidate"] = null;
  if (data.status === "candidate_ready") {
    const item = record(data.candidate);
    if (
      typeof item.candidate_id !== "string" ||
      !uuid.test(item.candidate_id) ||
      typeof item.label !== "string" ||
      !item.label.trim() ||
      Array.from(item.label).length > 128 ||
      /\p{C}/u.test(item.label)
    )
      throw new Error("Invalid chat candidate");
    candidate = { candidate_id: item.candidate_id, label: item.label };
  } else if (data.candidate !== null) {
    throw new Error("Unexpected chat candidate");
  }
  if (
    (data.status === "candidate_ready" || data.status === "awaiting_bot") &&
    data.attempt_expires_at === null
  )
    throw new Error("Missing attempt expiry");
  return {
    group_id: data.group_id,
    mode: data.mode,
    status: data.status,
    action: data.action,
    candidate,
    attempt_expires_at: data.attempt_expires_at,
    verified_at: data.verified_at,
    registration_complete: false,
    access_scope: "registration",
  };
}

export function validTelegramLaunch(value: string) {
  return (
    /^https:\/\/t\.me\/[a-z][a-z0-9_]{1,28}bot\?startgroup=[A-Za-z0-9_-]{43}&admin=manage_chat$/i.test(
      value,
    ) && !/\s/.test(value)
  );
}

function decodeAttempt(value: unknown, groupId: string): AttemptIssued {
  const data = record(value);
  const connection = decodeConnection(data.connection, groupId);
  const launch = data.launch_url;
  if (
    (import.meta.env.MODE === "production"
      ? typeof launch !== "string" || !validTelegramLaunch(launch)
      : launch !== null) ||
    !timestamp(data.expires_at) ||
    connection.status !== "awaiting_bot" ||
    connection.attempt_expires_at !== data.expires_at
  )
    throw new Error("Invalid connection attempt");
  return {
    connection,
    expires_at: data.expires_at,
    launch_url: typeof launch === "string" ? launch : null,
  };
}

// Scope is provided by Agent 01 from an authenticated RegistrationState.
// No session/token storage, SDK, alternate fetch client or automatic retries.
export function createCompletionApi(
  client: ReturnType<typeof createApiClient>,
  context: { sessionId: string; groupId: string },
) {
  const { sessionId, groupId } = context;
  if (!uuid.test(sessionId) || !uuid.test(groupId))
    throw new Error("Invalid registration context");
  const headers = { "X-Registration-Session-ID": sessionId };
  const decode = (value: unknown) => decodeConnection(value, groupId);
  const empty: EmptyBody = {};
  return {
    groupId,
    read: (signal: AbortSignal) =>
      client.request({ path: root, headers, signal, decode }),
    issue: (signal: AbortSignal) =>
      client.request({
        path: attempt,
        method: "POST",
        body: empty,
        headers,
        signal,
        decode: (value) => decodeAttempt(value, groupId),
      }),
    confirm: (candidateId: string, signal: AbortSignal) => {
      if (!uuid.test(candidateId)) throw new Error("Invalid chat candidate");
      const body: ConfirmBody = { candidate_id: candidateId };
      return client.request({
        path: confirm,
        method: "POST",
        body,
        headers,
        signal,
        decode,
      });
    },
    verify: (signal: AbortSignal) =>
      client.request({
        path: verify,
        method: "POST",
        body: empty,
        headers,
        signal,
        decode,
      }),
    cancel: (signal: AbortSignal) =>
      client.request({
        path: attempt,
        method: "DELETE",
        headers,
        signal,
        decode,
      }),
  };
}

export type CompletionApi = ReturnType<typeof createCompletionApi>;
