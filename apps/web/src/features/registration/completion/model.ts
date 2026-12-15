import { ApiFailure } from "../../../shared/api/client";
import type { CompletionApi, ConnectionState } from "./api";
import type { CompletionState, ConnectionErrorReason } from "./CompletionView";

export type ConnectionIntent =
  | "refresh"
  | "open"
  | "check"
  | "confirm"
  | "cancel"
  | "restart";

// No independent flow/controller: Agent 01 owns the snapshot, busy lock,
// abort/epoch handling and transitions. Each call performs at most one
// operation. A missing/invalidated snapshot always forces a read.
export async function executeConnectionIntent(
  api: CompletionApi,
  snapshot: ConnectionState | undefined,
  intent: ConnectionIntent,
  signal: AbortSignal,
  openLink?: (url: string) => void,
): Promise<ConnectionState> {
  if (!snapshot || snapshot.group_id !== api.groupId || intent === "refresh")
    return api.read(signal);
  switch (intent) {
    case "open":
    case "restart":
      if (snapshot.action === "install") {
        const issued = await api.issue(signal);
        if (!signal.aborted && issued.launch_url) openLink?.(issued.launch_url);
        return issued.connection;
      }
      break;
    case "confirm":
      if (snapshot.action === "confirm" && snapshot.candidate)
        return api.confirm(snapshot.candidate.candidate_id, signal);
      break;
    case "cancel":
      if (snapshot.action === "confirm" || snapshot.action === "await_bot")
        return api.cancel(signal);
      break;
    case "check":
      if (snapshot.action === "verify" || snapshot.action === "recover")
        return api.verify(signal);
      break;
  }
  return api.read(signal);
}

export function connectionView(
  state: ConnectionState,
  verifiedByConfirm = false,
): CompletionState {
  if (state.status === "verified" && state.action === "none")
    return {
      kind: "connected",
      path: verifiedByConfirm ? "install" : "membership",
    };
  switch (state.action) {
    case "install":
      return state.status === "expired"
        ? { kind: "attempt-expired" }
        : { kind: "install", synthetic: import.meta.env.MODE !== "production" };
    case "wait_for_installer":
      return { kind: "waiting-for-participant" };
    case "await_bot":
      return { kind: "awaiting-bot" };
    case "confirm":
      return { kind: "confirm-chat", chatTitle: state.candidate?.label ?? "" };
    case "recover":
      return { kind: "recovery" };
    case "verify": {
      if (state.status === "pending") return { kind: "recovery" };
      const reasons: Partial<
        Record<ConnectionState["status"], ConnectionErrorReason>
      > = {
        bot_missing: "not-found",
        insufficient_permissions: "permissions",
        not_member: "not-member",
        connection_lost: "lost",
        observation_stale: "stale",
      };
      const reason = reasons[state.status];
      return reason
        ? {
            kind: "check-error",
            path: "membership",
            reason,
            canOpenTelegram: false,
          }
        : { kind: "membership" };
    }
    default:
      return { kind: "recovery" };
  }
}

// On any failure the owner must invalidate the previous actionable snapshot.
// Retry starts with GET, never a blind POST/DELETE or a cached success.
export function connectionFailure(error: unknown): CompletionState {
  if (error instanceof ApiFailure) {
    const code = error.serverError?.code;
    if (error.status === 401 || code === "session_context_mismatch")
      return { kind: "blocked", reason: "session" };
    if (error.kind === "invalid-response")
      return {
        kind: "recovery",
        message: "Не удалось подтвердить состояние. Обновите регистрацию.",
      };
    switch (code) {
      case "telegram_lk_verification_required":
        return { kind: "blocked", reason: "lk" };
      case "telegram_enrollment_required":
        return { kind: "blocked", reason: "enrollment" };
      case "telegram_group_required":
        return { kind: "blocked", reason: "group" };
      case "telegram_consents_required":
        return { kind: "blocked", reason: "consent" };
      case "telegram_waiting_for_installer":
        return { kind: "waiting-for-participant" };
      case "telegram_connection_expired":
        return { kind: "attempt-expired" };
    }
    const reason =
      code === "telegram_bot_missing"
        ? "not-found"
        : code === "telegram_bot_permissions_insufficient"
          ? "permissions"
          : code === "telegram_membership_not_confirmed"
            ? "not-member"
            : code === "telegram_installer_not_admin"
              ? "not-admin"
              : code === "telegram_connection_lost"
                ? "lost"
                : code === "telegram_observation_stale"
                  ? "stale"
                  : code === "telegram_chat_conflict"
                    ? "conflict"
                    : code === "telegram_candidate_invalid"
                      ? "candidate-invalid"
                      : undefined;
    if (reason)
      return {
        kind: "check-error",
        path: "membership",
        reason,
        canOpenTelegram: false,
      };
  }
  return {
    kind: "recovery",
    message: "Не удалось уточнить результат. Проверьте статус подключения.",
  };
}
