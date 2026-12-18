import { describe, expect, it, vi } from "vitest";
import { ApiFailure, createApiClient } from "../../../shared/api/client";
import { createCompletionApi, decodeConnection } from "./api";
import type { ConnectionState } from "./api";
import {
  connectionFailure,
  connectionView,
  executeConnectionIntent,
} from "./model";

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
    [snapshot({ mode: "verify", action: "verify" }), "membership"],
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
    {
      ...candidate,
      candidate: { candidate_id: candidateId, label: "\u202eX" },
    },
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
  ] as const)("maps business failure %s", (code, kind, reason) => {
    const error = new ApiFailure("http", 409, {
      code,
      message: "",
      request_id: "fixture",
    });
    expect(connectionFailure(error)).toMatchObject({ kind, reason });
  });

  it("uses five operations and shared request policy", async () => {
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
    const first = await api.read(signal);
    const issued = await executeConnectionIntent(api, first, "open", signal);
    const selected = await api.read(signal);
    expect(issued.status).toBe("awaiting_bot");
    await executeConnectionIntent(api, selected, "cancel", signal);
    await executeConnectionIntent(api, selected, "confirm", signal);
    await executeConnectionIntent(
      api,
      snapshot({ mode: "verify", action: "verify" }),
      "check",
      signal,
    );
    const prefix = "/api/registration/telegram-connection";
    const calls = transport.mock.calls.map(([url, init]) => [
      (url as URL).pathname.slice(prefix.length),
      init?.method,
      init?.body,
    ]);
    expect(calls).toEqual([
      ["", "GET", undefined],
      ["/attempt", "POST", "{}"],
      ["", "GET", undefined],
      ["/attempt", "DELETE", undefined],
      ["/confirm", "POST", JSON.stringify({ candidate_id: candidateId })],
      ["/verify", "POST", "{}"],
    ]);
    for (const [, init] of transport.mock.calls) {
      const headers = new Headers(init?.headers);
      expect(headers.get("X-Registration-Session-ID")).toBe(sessionId);
      expect(init?.credentials).toBe("same-origin");
      expect(init?.cache).toBe("no-store");
      expect(init?.signal?.aborted).toBe(false);
    }
  });

  it("refreshes unknown results instead of repeating a write", async () => {
    const pending = snapshot({ status: "pending", action: "recover" });
    const transport = vi
      .fn<typeof fetch>()
      .mockImplementation(async () => new Response(JSON.stringify(pending)));
    const client = createApiClient(
      new URL("https://studgroup.test/api/"),
      transport,
      () => true,
    );
    const api = createCompletionApi(client, { sessionId, groupId });
    await executeConnectionIntent(api, undefined, "confirm", signal);
    await executeConnectionIntent(api, linked, "open", signal);
    expect(transport.mock.calls.map(([, options]) => options?.method)).toEqual([
      "GET",
      "GET",
    ]);
  });
});

it("limits install links to the expected Telegram parameters", async () => {
  const { validTelegramLaunch } = await import("./api");
  const valid =
    "https://t.me/StudyBot?startgroup=" + "a".repeat(43) + "&admin=manage_chat";
  expect(validTelegramLaunch(valid)).toBe(true);
  for (const invalid of [
    valid + "&other=true",
    valid.replace("t.me", "example.org"),
    valid.replace("manage_chat", "delete_messages"),
    valid + "\n",
  ])
    expect(validTelegramLaunch(invalid)).toBe(false);
});

it("forwards the caller abort immediately while the Telegram deadline is active", async () => {
  const caller = new AbortController();
  const transport = vi
    .fn<typeof fetch>()
    .mockImplementation(
      (_url, init) =>
        new Promise((_resolve, reject) =>
          init?.signal?.addEventListener("abort", () =>
            reject(new Error("cancelled")),
          ),
        ),
    );
  const api = createCompletionApi(
    createApiClient(
      new URL("https://studgroup.test/api/"),
      transport,
      () => true,
    ),
    { sessionId, groupId },
  );
  const result = api.issue(caller.signal);
  caller.abort();
  expect(transport.mock.calls[0]?.[1]?.signal?.aborted).toBe(true);
  await expect(result).rejects.toMatchObject({ kind: "aborted" });
  expect(transport).toHaveBeenCalledOnce();
});
