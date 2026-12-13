import { describe, expect, it, vi } from "vitest";
import { ApiFailure, createApiClient } from "../../../shared/api/client";
import type { RegistrationState } from "../api";
import {
  classifyAcademicFailure,
  createAcademicGroupApi,
  type AcademicRequest,
} from "./api";

const context = "00000000-0000-4000-8000-000000000002";
const user = "00000000-0000-4000-8000-000000000001";
const input = { institution_id: "ranepa", group_code: " demo-01.2 " };

function state(): RegistrationState {
  return {
    user_id: user,
    registration_session_id: context,
    display_name: "Synthetic",
    academic_group: null,
    next_step: "academic_group",
    registration_complete: false,
    access_scope: "registration",
    session_expires_at: new Date(Date.now() + 60_000).toISOString(),
  };
}

function saved(): RegistrationState {
  return {
    ...state(),
    next_step: "university_account",
    academic_group: {
      id: "00000000-0000-4000-8000-000000000003",
      institution_id: "ranepa",
      group_code: "DEMO-01.2",
    },
  };
}

function request(prior = state()): AcademicRequest {
  return { state: prior, signal: new AbortController().signal };
}

function response(data: unknown, status = 200) {
  return new Response(JSON.stringify(data), { status });
}

function setup() {
  const fetcher = vi.fn<typeof fetch>();
  const client = createApiClient(
    new URL("https://example.test/api/"),
    fetcher,
    () => true,
  );
  return { fetcher, api: createAcademicGroupApi(client) };
}

function deferred() {
  let resolve!: (value: Response) => void;
  let reject!: (error: Error) => void;
  const promise = new Promise<Response>((yes, no) => {
    resolve = yes;
    reject = no;
  });
  return { promise, resolve, reject };
}

describe("academic group API", () => {
  it("uses the protected catalog, shared transport and explicit context", async () => {
    const { api, fetcher } = setup();
    const catalog = { institutions: [{ id: "ranepa", name: "РАНХиГС" }] };
    fetcher.mockResolvedValueOnce(response(catalog));
    const scope = request();
    await expect(api.institutions(scope)).resolves.toEqual(catalog);
    const [url, init] = fetcher.mock.calls[0]!;
    expect(String(url)).toBe(
      "https://example.test/api/registration/institutions",
    );
    expect(init?.method).toBe("GET");
    expect(new Headers(init?.headers).get("X-Registration-Session-ID")).toBe(
      context,
    );
    expect(init?.credentials).toBe("same-origin");
    expect(init?.cache).toBe("no-store");
    expect(init?.signal).toBe(scope.signal);
  });

  it("accepts an empty catalog but rejects invalid entries and duplicate IDs", async () => {
    const { api, fetcher } = setup();
    const entry = { id: "ranepa", name: "РАНХиГС" };
    fetcher.mockResolvedValueOnce(response({ institutions: [] }));
    await expect(api.institutions(request())).resolves.toEqual({
      institutions: [],
    });
    for (const catalog of [
      {},
      { institutions: [{ id: "ranepa" }] },
      { institutions: [entry, entry] },
    ]) {
      fetcher.mockResolvedValueOnce(response(catalog));
      await expect(api.institutions(request())).rejects.toMatchObject({
        kind: "invalid-response",
      });
    }
  });

  it("sends raw input only, accepts canonical server state and restores it", async () => {
    const { api, fetcher } = setup();
    const result = saved();
    fetcher
      .mockResolvedValueOnce(response(result))
      .mockResolvedValueOnce(response(result));
    await expect(api.save(request(), input)).resolves.toEqual(result);
    const [url, init] = fetcher.mock.calls[0]!;
    expect(String(url)).toBe(
      "https://example.test/api/registration/academic-group",
    );
    expect(init?.method).toBe("PUT");
    expect(JSON.parse(String(init?.body))).toEqual(input);
    expect(new Headers(init?.headers).get("X-Registration-Session-ID")).toBe(
      context,
    );
    await expect(api.restore(request())).resolves.toEqual(result);
    expect(String(fetcher.mock.calls[1]?.[0])).toBe(
      "https://example.test/api/registration/state",
    );
  });

  it("accepts a later canonical step on idempotent group save", async () => {
    const { api, fetcher } = setup();
    const later = { ...saved(), next_step: "bot_connection" };
    fetcher.mockResolvedValueOnce(response(later));
    await expect(api.save(request(saved()), input)).resolves.toEqual(later);
  });

  it("rejects foreign context, nonadvancing save and regressed selection", async () => {
    const { api, fetcher } = setup();
    fetcher.mockResolvedValueOnce(
      response({ ...saved(), registration_session_id: user }),
    );
    await expect(api.save(request(), input)).rejects.toMatchObject({
      status: 409,
    });
    fetcher.mockResolvedValueOnce(response(state()));
    await expect(api.save(request(), input)).rejects.toMatchObject({
      kind: "invalid-response",
    });
    fetcher.mockResolvedValueOnce(response(state()));
    await expect(api.restore(request(saved()))).rejects.toMatchObject({
      kind: "invalid-response",
    });
  });

  it("discards late write success after a newer restore, even without fetch abort", async () => {
    const { api, fetcher } = setup();
    const late = deferred();
    fetcher
      .mockReturnValueOnce(late.promise)
      .mockResolvedValueOnce(response(saved()));
    const write = api.save(request(), input);
    const discarded = expect(write).rejects.toMatchObject({ kind: "aborted" });
    await expect(api.restore(request())).resolves.toMatchObject({
      next_step: "university_account",
    });
    late.resolve(response(saved()));
    await discarded;
  });

  it("discards late errors after invalidation and late catalogs after abort", async () => {
    const { api, fetcher } = setup();
    const late = deferred();
    fetcher.mockReturnValueOnce(late.promise);
    const pending = api.restore(request());
    const discarded = expect(pending).rejects.toMatchObject({
      kind: "aborted",
    });
    api.invalidate();
    late.reject(new Error("synthetic transport failure"));
    await discarded;

    const catalog = deferred();
    const abort = new AbortController();
    fetcher.mockReturnValueOnce(catalog.promise);
    const loading = api.institutions({ state: state(), signal: abort.signal });
    const ignored = expect(loading).rejects.toMatchObject({ kind: "aborted" });
    abort.abort();
    catalog.resolve(response({ institutions: [] }));
    await ignored;
  });

  it("rejects expired session before transport and expired server state", async () => {
    const { api, fetcher } = setup();
    const expired = new Date(Date.now() - 1).toISOString();
    await expect(
      api.institutions(request({ ...state(), session_expires_at: expired })),
    ).rejects.toMatchObject({ status: 401 });
    expect(fetcher).not.toHaveBeenCalled();
    fetcher.mockResolvedValueOnce(
      response({ ...saved(), session_expires_at: expired }),
    );
    await expect(api.restore(request())).rejects.toMatchObject({ status: 401 });
  });

  it("keeps an uncertain write as an error and recovers via explicit state read", async () => {
    const { api, fetcher } = setup();
    fetcher
      .mockResolvedValueOnce(response({}, 503))
      .mockResolvedValueOnce(response(saved()));
    await expect(api.save(request(), input)).rejects.toMatchObject({
      status: 503,
    });
    expect(fetcher).toHaveBeenCalledTimes(1);
    await expect(api.restore(request())).resolves.toMatchObject({
      next_step: "university_account",
    });
    expect(fetcher).toHaveBeenCalledTimes(2);
  });
});

describe("academic failure mapping", () => {
  it.each([
    [401, "session_invalid", "reauthenticate"],
    [409, "session_context_mismatch", "reauthenticate"],
    [409, "unknown", "reauthenticate"],
    [409, "registration_step_conflict", "restore-state"],
    [409, "academic_group_unavailable", "group-unavailable"],
    [422, "academic_group_code_invalid", "invalid-group"],
    [422, "institution_not_supported", "invalid-institution"],
    [422, "validation_error", "invalid-request"],
    [403, "origin_not_allowed", "blocked"],
    [503, "registration_disabled", "blocked"],
    [503, "dependency_unavailable", "unavailable"],
    [500, "internal_error", "unexpected"],
  ] as const)("maps %i %s to %s", (status, code, expected) => {
    expect(
      classifyAcademicFailure(
        new ApiFailure("http", status, {
          code,
          message: "Synthetic server message",
          request_id: "synthetic-request",
        }),
      ),
    ).toBe(expected);
  });

  it("distinguishes cancellation, malformed response and offline state", () => {
    expect(classifyAcademicFailure(new ApiFailure("aborted"))).toBe("discard");
    expect(classifyAcademicFailure(new ApiFailure("invalid-response"))).toBe(
      "reauthenticate",
    );
    expect(classifyAcademicFailure(new ApiFailure("offline"))).toBe("network");
  });
});
