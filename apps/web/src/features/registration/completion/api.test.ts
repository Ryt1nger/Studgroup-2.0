import { describe, expect, it, vi } from "vitest";
import { ApiFailure, createApiClient } from "../../../shared/api/client";
import { createCompletionApi, decodeConnection } from "./api";
import type { ConnectionState } from "./api";
import { connectionFailure, connectionView, executeConnectionIntent } from "./model";

const groupId = "00000000-0000-4000-8000-000000000001";
const sessionId = "00000000-0000-4000-8000-000000000002";
const candidateId = "00000000-0000-4000-8000-000000000003";
const expires = "2026-12-13T23:59:00Z";
const signal = new AbortController().signal;

function snapshot(overrides: Partial<ConnectionState> = {}): ConnectionState {
  return {
    group_id: groupId,
    mode: "install",
    status: "not_started",
    action: "install",
    candidate: null,
    attempt_expires_at: null,
    verified_at: null,
    registration_complete: false,
    access_scope: "registration",
    ...overrides,
  };
}

const candidate = snapshot({
  status: "candidate_ready",
  action: "confirm",
  candidate: { candidate_id: candidateId, label: "Тестовый чат" },
  attempt_expires_at: expires,
});
const linked = snapshot({
  mode: "verify",
  status: "verified",
  action: "none",
  verified_at: expires,
});

describe("completion contract", () => {
  it.each([
    [snapshot(), "install"],
    [snapshot({ status: "expired" }), "attempt-expired"],
    [
      snapshot({
        mode: "verify",
        status: "pending",
        action: "wait_for_installer",
      }),
      "waiting-for-participant",
    ],
    [snapshot({ status: "pending", action: "recover" }), "recovery"],
    [
      snapshot({ mode: "verify", action: "verify" }),
      "membership",
    ],
    [
      snapshot({
        status: "awaiting_bot",
        action: "await_bot",
        attempt_expires_at: expires,
      }),
      "awaiting-bot",
    ],
    [candidate, "confirm-chat"],
    [linked, "connected"],
  ] as const)("maps server action without completion", (data, kind) => {
    expect(connectionView(decodeConnection(data, groupId)).kind).toBe(kind);
  });

  it.each([
    { ...linked, registration_complete: true },
    { ...linked, verified_at: null },
    { ...linked, action: "install" },
    { ...candidate, candidate: { candidate_id: candidateId, label: " " } },
    { ...candidate, candidate: null },
    { ...candidate, candidate: { candidate_id: candidateId, label: "\u202eX" } },
    { ...snapshot(), group_id: sessionId },
  ])("rejects malformed or wrong-context response", (data) => {
    expect(() => decodeConnection(data, groupId)).toThrow();
  });

  it.each([
    ["bot_missing", "not-found"],
    ["insufficient_permissions", "permissions"],
    ["not_member", "not-member"],
    ["connection_lost", "lost"],
    ["observation_stale", "stale"],
  ] as const)("maps negative bound state %s", (status, reason) => {
    expect(
      connectionView(snapshot({ mode: "verify", status, action: "verify" })),
    ).toMatchObject({
      kind: "check-error",
      path: "membership",
      reason,
      canOpenTelegram: false,
    });
  });

  it.each([
    ["telegram_lk_verification_required", "blocked", "lk"],
    ["telegram_enrollment_required", "blocked", "enrollment"],
    ["telegram_group_required", "blocked", "group"],
    ["telegram_consents_required", "blocked", "consent"],
    ["session_context_mismatch", "blocked", "session"],
    ["telegram_observation_stale", "check-error", "stale"],
    ["telegram_bot_permissions_insufficient", "check-error", "permissions"],
    ["telegram_installer_not_admin", "check-error", "not-admin"],
    ["telegram_membership_not_confirmed", "check-error", "not-member"],
  ])("maps business failure %s", (code, kind, reason) => {
    const error = new ApiFailure("http", 409, {
      code: code!,
      message: "",
      request_id: "fixture",
    });
    expect(connectionFailure(error)).toMatchObject({ kind, reason });
  });

  it("uses every canonical operation and the shared request policy", async () => {
    const transport = vi.fn<typeof fetch>();
    const client = createApiClient(
      new URL("https://studgroup.test/api/"),
      transport,
      () => true,
    );
    const api = createCompletionApi(client, { sessionId, groupId });
    const awaiting = snapshot({
      status: "awaiting_bot",
      action: "await_bot",
      attempt_expires_at: expires,
    });
    const response = (data: unknown) =>
      new Response(JSON.stringify(data), { status: 200 });
    transport
      .mockResolvedValueOnce(response(snapshot()))
      .mockResolvedValueOnce(
        response({
          connection: awaiting,
          launch_url: null,
          expires_at: expires,
        }),
      )
      .mockResolvedValueOnce(response(candidate))
      .mockResolvedValueOnce(response(snapshot()))
      .mockResolvedValueOnce(response(linked))
      .mockResolvedValueOnce(response(linked));
    const first = await executeConnectionIntent(api, undefined, "refresh", signal);
    const issued = await executeConnectionIntent(api, first, "open", signal);
    const selected = await executeConnectionIntent(api, issued, "refresh", signal);
    await executeConnectionIntent(api, selected, "cancel", signal);
    await executeConnectionIntent(api, selected, "confirm", signal);
    await executeConnectionIntent(
      api,
      snapshot({ mode: "verify", action: "verify" }),
      "check",
      signal,
    );
    const calls = transport.mock.calls.map(([url, init]) => ({
      path: (url as URL).pathname,
      method: init?.method,
      body: init?.body,
    }));
    expect(calls).toEqual([
      { path: "/api/registration/telegram-connection", method: "GET", body: undefined },
      { path: "/api/registration/telegram-connection/attempt", method: "POST", body: "{}" },
      { path: "/api/registration/telegram-connection", method: "GET", body: undefined },
      { path: "/api/registration/telegram-connection/attempt", method: "DELETE", body: undefined },
      { path: "/api/registration/telegram-connection/confirm", method: "POST", body: JSON.stringify({ candidate_id: candidateId }) },
      { path: "/api/registration/telegram-connection/verify", method: "POST", body: "{}" },
    ]);
    for (const [, init] of transport.mock.calls) {
      expect(new Headers(init?.headers).get("X-Registration-Session-ID")).toBe(sessionId);
      expect(init?.credentials).toBe("same-origin");
      expect(init?.cache).toBe("no-store");
      expect(init?.signal).toBe(signal);
    }
  });

  it("refreshes unknown results instead of repeating a write", async () => {
    const transport = vi.fn<typeof fetch>().mockResolvedValue(
      new Response(JSON.stringify(snapshot({ status: "pending", action: "recover" }))),
    );
    const api = createCompletionApi(
      createApiClient(new URL("https://studgroup.test/api/"), transport, () => true),
      { sessionId, groupId },
    );
    await executeConnectionIntent(api, undefined, "confirm", signal);
    await executeConnectionIntent(api, linked, "open", signal);
    expect(transport.mock.calls.map(([, options]) => options?.method)).toEqual([
      "GET",
      "GET",
    ]);
  });
});
