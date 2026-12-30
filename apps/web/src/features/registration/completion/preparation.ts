import type { createApiClient } from "../../../shared/api/client";
import type {
  CompletionState,
  PreparationRows,
  PreparationTaskState,
} from "./CompletionView";

// Canonical OpenAPI published by Agent 04 in PR 21, c4486b1e3c4a13982134cdc8ddd899a1f2397789.
// The pinned server base predates those generated types. Decode straight to
// presentation (not a copied DTO). The common controller supplies its own
// canonical RegistrationState decoder for POST complete after integration.
const preparationPath = "/registration/preparation";
const completionPath = "/registration/complete";
const jobStatuses = [
  "not_started",
  "queued",
  "running",
  "retry_wait",
  "succeeded",
  "failed",
] as const;
const stages = ["waiting", "collecting", "persisting", "done"] as const;

export interface PreparationProjection {
  readonly rows: PreparationRows;
  readonly canComplete: boolean;
  readonly admitted: boolean;
  readonly blockers: readonly string[];
  readonly captchaFailed?: boolean;
  readonly credentialsRejected: boolean;
}

function record(value: unknown): Record<string, unknown> {
  if (!value || typeof value !== "object" || Array.isArray(value))
    throw new Error("Invalid preparation response");
  return value as Record<string, unknown>;
}

function decodeJob(value: unknown): PreparationTaskState {
  const job = record(value);
  if (
    !jobStatuses.some((status) => status === job.status) ||
    !stages.some((stage) => stage === job.stage) ||
    typeof job.attempts !== "number" ||
    !Number.isSafeInteger(job.attempts) ||
    job.attempts < 0 ||
    !(job.error_code === null || typeof job.error_code === "string")
  )
    throw new Error("Invalid preparation job");
  switch (job.status) {
    case "running":
      return "running";
    case "succeeded":
      if (job.stage !== "done") throw new Error("Incomplete preparation job");
      return "done";
    case "failed":
      return "error";
    default:
      return "pending";
  }
}

export function decodePreparation(value: unknown): PreparationProjection {
  const data = record(value);
  const shared = decodeJob(data.shared);
  const personal = decodeJob(data.personal);
  const personalJob = record(data.personal);
  if (
    typeof data.registration_complete !== "boolean" ||
    typeof data.can_complete !== "boolean" ||
    (data.access_scope !== "registration" && data.access_scope !== "product") ||
    !Array.isArray(data.blockers) ||
    !data.blockers.every((code): code is string => typeof code === "string")
  )
    throw new Error("Invalid preparation response");
  const blockers: string[] = data.blockers;
  const complete = data.registration_complete;
  const admitted = complete && data.access_scope === "product";
  if (
    (data.can_complete &&
      (blockers.length !== 0 || shared !== "done" || personal !== "done")) ||
    (data.access_scope === "product" && (!admitted || !data.can_complete))
  )
    throw new Error("Invalid admission response");
  const lacksLk =
    blockers.includes("academic_group_required") ||
    blockers.includes("university_consent_required") ||
    blockers.includes("university_verification_required");
  const invalidPersonal =
    lacksLk ||
    blockers.includes("academic_enrollment_required") ||
    blockers.includes("personal_evidence_changed");
  const personalStatus =
    personal === "done" && invalidPersonal ? "pending" : personal;
  const sharedStatus =
    shared === "done" &&
    (blockers.includes("public_data_pending") ||
      blockers.includes("shared_evidence_changed"))
      ? "pending"
      : shared;
  // Personal is one aggregate job. Never invent individual dataset stages.
  const lk = lacksLk
    ? personal === "error"
      ? "error"
      : personal === "running"
        ? "running"
        : "pending"
    : "done";
  return {
    rows: {
      lk,
      "group-schedule": sharedStatus,
      "personal-schedule": personalStatus,
      attendance: personalStatus,
      performance: personalStatus,
      admission: admitted ? "done" : "pending",
    },
    canComplete: data.can_complete,
    admitted,
    blockers,
    ...(personal === "error" &&
    typeof personalJob.error_code === "string" &&
    personalJob.error_code.startsWith("captcha_")
      ? { captchaFailed: true }
      : {}),
    credentialsRejected:
      personal === "error" &&
      personalJob.error_code === "credentials_rejected" &&
      blockers.includes("university_verification_required"),
  };
}

export function preparationView(state: PreparationProjection): CompletionState {
  if (state.admitted) return { kind: "ready" };
  return {
    kind: "preparing",
    rows: state.rows,
    ...(state.captchaFailed ? { captchaFailed: true } : {}),
    telegram: state.blockers.includes("telegram_membership_required")
      ? "pending"
      : "done",
    canComplete: state.canComplete,
    failed: Object.values(state.rows).includes("error"),
  };
}

export function createPreparationApi<T>(
  client: ReturnType<typeof createApiClient>,
  context: { sessionId: string; groupId: string; userId: string },
  decodeRegistrationState: (value: unknown) => T,
) {
  const headers = { "X-Registration-Session-ID": context.sessionId };
  return {
    read: (signal: AbortSignal) =>
      client.request({
        path: preparationPath,
        headers,
        signal,
        decode: decodePreparation,
      }),
    complete: (state: PreparationProjection, signal: AbortSignal) => {
      if (!state.canComplete || state.admitted)
        throw new Error("Server has not permitted completion");
      return client.request({
        path: completionPath,
        method: "POST",
        headers,
        signal,
        body: {},
        decode: (value) => {
          const data = record(value);
          const group = record(data.academic_group);
          if (
            data.registration_session_id !== context.sessionId ||
            data.user_id !== context.userId ||
            group.id !== context.groupId
          )
            throw new Error("Registration context changed");
          // Never emit ready here. Re-read canonical preparation and common
          // registration after completion; the common controller owns access.
          return decodeRegistrationState(value);
        },
      });
    },
  };
}
