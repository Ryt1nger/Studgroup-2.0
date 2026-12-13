import { describe, expect, it, vi } from "vitest";
import { ApiFailure, createApiClient } from "../../../shared/api/client";
import type { AcademicRequest } from "./api";
import {
  classifyUniversityAccountFailure,
  createUniversityAccountApi,
  makeConsentAcceptances,
  type ConsentDocuments,
  type UniversityAccount,
} from "./universityAccountApi";

const userId = "00000000-0000-4000-8000-000000000001";
const sessionId = "00000000-0000-4000-8000-000000000002";
const groupId = "00000000-0000-4000-8000-000000000003";
const operationId = "00000000-0000-4000-8000-000000000004";

function scope(): AcademicRequest {
  return {
    signal: new AbortController().signal,
    state: {
      user_id: userId,
      registration_session_id: sessionId,
      display_name: "Synthetic",
      next_step: "university_account",
      academic_group: {
        id: groupId,
        institution_id: "ranepa",
        group_code: "DEMO",
      },
      registration_complete: false,
      access_scope: "registration",
      session_expires_at: new Date(Date.now() + 60_000).toISOString(),
    },
  };
}

const empty: UniversityAccount = {
  credentials_status: "not_saved",
  verification_status: "not_verified",
  revision: 0,
  storage_consent_status: "required",
  access_consent_status: "required",
};

const saved: UniversityAccount = {
  credentials_status: "saved",
  verification_status: "not_verified",
  revision: 1,
  storage_consent_status: "accepted",
  access_consent_status: "accepted",
};

const removed: UniversityAccount = {
  credentials_status: "not_saved",
  verification_status: "not_verified",
  revision: 2,
  storage_consent_status: "withdrawn",
  access_consent_status: "withdrawn",
};

const documents: ConsentDocuments = {
  documents: [
    {
      purpose: "university_account_storage",
      version: "lk-storage-test-v1",
      document_sha256: "a".repeat(64),
      text: "Synthetic storage test",
      synthetic: true,
    },
    {
      purpose: "university_account_access",
      version: "lk-access-test-v1",
      document_sha256: "b".repeat(64),
      text: "Synthetic access test",
      synthetic: true,
    },
  ],
};

const choices = {
  university_account_storage: true,
  university_account_access: true,
};

function payload() {
  return {
    login: "synthetic",
    password: "  synthetic Пароль  ",
    consents: makeConsentAcceptances(documents, choices),
  };
}

function response(value: unknown, status = 200) {
  return new Response(JSON.stringify(value), { status });
}

function setup() {
  const fetcher = vi.fn<typeof fetch>();
  const client = createApiClient(
    new URL("https://example.test/api/"),
    fetcher,
    () => true,
  );
  return {
    fetcher,
    api: createUniversityAccountApi(client, () => operationId),
  };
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

describe("university account API", () => {
  it("reads exact synthetic documents and independent account statuses", async () => {
    const { api, fetcher } = setup();
    const mixed = { ...saved, access_consent_status: "required" };
    fetcher
      .mockResolvedValueOnce(response(documents))
      .mockResolvedValueOnce(response(mixed));
    const request = scope();
    await expect(api.documents(request)).resolves.toEqual(documents);
    await expect(api.state(request)).resolves.toEqual(mixed);
    const [url, init] = fetcher.mock.calls[0]!;
    expect(String(url)).toBe(
      "https://example.test/api/registration/university-account/consent",
    );
    expect(new Headers(init?.headers).get("X-Registration-Session-ID")).toBe(
      sessionId,
    );
    expect(init?.credentials).toBe("same-origin");
    expect(init?.cache).toBe("no-store");
    expect(init?.signal).toBe(request.signal);
    expect(String(fetcher.mock.calls[1]?.[0])).toBe(
      "https://example.test/api/registration/university-account",
    );
  });

  it("rejects duplicate, missing, or nonsynthetic documents", async () => {
    const { api, fetcher } = setup();
    for (const invalid of [
      { documents: [] },
      { documents: [documents.documents[0], documents.documents[0]] },
      {
        documents: documents.documents.map((doc) => ({
          ...doc,
          synthetic: false,
        })),
      },
    ]) {
      fetcher.mockResolvedValueOnce(response(invalid));
      await expect(api.documents(scope())).rejects.toMatchObject({
        kind: "invalid-response",
      });
    }
  });

  it("requires separate affirmative choices and exact document metadata", () => {
    for (const purpose of Object.keys(choices)) {
      expect(() =>
        makeConsentAcceptances(documents, { ...choices, [purpose]: false }),
      ).toThrow(ApiFailure);
    }
    expect(makeConsentAcceptances(documents, choices)).toEqual(
      documents.documents.map((doc) => ({
        purpose: doc.purpose,
        version: doc.version,
        document_sha256: doc.document_sha256,
        accepted: true,
      })),
    );
  });

  it("saves with CAS and operation ID without retaining credentials", async () => {
    const { api, fetcher } = setup();
    fetcher.mockResolvedValueOnce(response(saved));
    const request = scope();
    const operation = api.begin(request, "save", empty);
    const data = payload();
    await expect(api.save(request, operation, data)).resolves.toEqual(saved);
    const [, init] = fetcher.mock.calls[0]!;
    expect(init?.method).toBe("PUT");
    expect(JSON.parse(String(init?.body))).toEqual({
      ...data,
      expected_revision: 0,
      operation_id: operationId,
    });
    expect(JSON.stringify(operation)).not.toContain(data.password);
    expect(operation).not.toHaveProperty("login");
    expect(operation).not.toHaveProperty("consents");
  });

  it("rejects an incomplete or duplicate consent array before transport", async () => {
    const { api, fetcher } = setup();
    const request = scope();
    const operation = api.begin(request, "save", empty);
    const data = payload();
    for (const consents of [
      data.consents.slice(0, 1),
      [data.consents[0]!, data.consents[0]!],
      data.consents.map((entry) => ({ ...entry, accepted: false })),
    ]) {
      await expect(
        api.save(request, operation, { ...data, consents }),
      ).rejects.toMatchObject({ status: 422 });
    }
    expect(fetcher).not.toHaveBeenCalled();
  });

  it("deletes with quoted revision and operation headers, without a body", async () => {
    const { api, fetcher } = setup();
    const request = scope();
    fetcher.mockResolvedValueOnce(response(removed));
    const operation = api.begin(request, "delete", saved);
    await expect(api.remove(request, operation)).resolves.toEqual(removed);
    const [, init] = fetcher.mock.calls[0]!;
    const headers = new Headers(init?.headers);
    expect(init?.method).toBe("DELETE");
    expect(headers.get("If-Match")).toBe('"1"');
    expect(headers.get("X-Operation-ID")).toBe(operationId);
    expect(headers.get("X-Registration-Session-ID")).toBe(sessionId);
    expect(init?.body).toBeUndefined();
  });

  it("treats a replay result as current status, not proof of original save", async () => {
    const { api, fetcher } = setup();
    const request = scope();
    fetcher.mockResolvedValueOnce(response(removed));
    const operation = api.begin(request, "save", empty);
    await expect(api.save(request, operation, payload())).resolves.toEqual(
      removed,
    );
  });

  it("rejects invalid status, unsafe revision, and secret response fields", async () => {
    const { api, fetcher } = setup();
    for (const invalid of [
      { ...empty, verification_status: "verified" },
      { ...saved, revision: Number.MAX_SAFE_INTEGER + 1 },
      { ...saved, password: "synthetic-secret" },
      { ...saved, access_consent_status: "unknown" },
    ]) {
      fetcher.mockResolvedValueOnce(response(invalid));
      await expect(api.state(scope())).rejects.toMatchObject({
        kind: "invalid-response",
      });
    }
  });

  it("reconciles an uncertain save without a second mutation or password", async () => {
    const { api, fetcher } = setup();
    const request = scope();
    const operation = api.begin(request, "save", empty);
    fetcher
      .mockResolvedValueOnce(response({}, 503))
      .mockResolvedValueOnce(response(saved))
      .mockResolvedValueOnce(
        response({ ...request.state, next_step: "bot_connection" }),
      );
    await expect(api.save(request, operation, payload())).rejects.toMatchObject({
      status: 503,
    });
    await expect(api.recover(request, operation)).resolves.toMatchObject({
      account: saved,
      registration: { next_step: "bot_connection" },
      revisionChanged: true,
    });
    expect(fetcher.mock.calls.map(([, init]) => init?.method)).toEqual([
      "PUT",
      "GET",
      "GET",
    ]);
    expect(fetcher.mock.calls.slice(1).every(([, init]) => !init?.body)).toBe(
      true,
    );
  });

  it("recovers an unchanged revision without asserting rollback", async () => {
    const { api, fetcher } = setup();
    const request = scope();
    const operation = api.begin(request, "delete", empty);
    fetcher
      .mockResolvedValueOnce(response(empty))
      .mockResolvedValueOnce(response(request.state));
    await expect(api.recover(request, operation)).resolves.toMatchObject({
      revisionChanged: false,
      account: empty,
    });
  });

  it("rejects an operation from another account or changed session", async () => {
    const { api, fetcher } = setup();
    const request = scope();
    const operation = api.begin(request, "save", empty);
    for (const state of [
      { ...request.state, user_id: sessionId },
      { ...request.state, registration_session_id: userId },
    ]) {
      await expect(
        api.save({ ...request, state }, operation, payload()),
      ).rejects.toMatchObject({ status: 409 });
    }
    expect(fetcher).not.toHaveBeenCalled();
  });

  it("rejects mismatched identity on recovery", async () => {
    const { api, fetcher } = setup();
    const request = scope();
    fetcher
      .mockResolvedValueOnce(response(saved))
      .mockResolvedValueOnce(
        response({ ...request.state, user_id: sessionId }),
      );
    const operation = api.begin(request, "save", empty);
    await expect(api.recover(request, operation)).rejects.toMatchObject({
      status: 409,
    });
  });

  it("discards late success and failure after invalidation or a newer read", async () => {
    const { api, fetcher } = setup();
    const request = scope();
    const late = deferred();
    fetcher
      .mockReturnValueOnce(late.promise)
      .mockResolvedValueOnce(response(empty));
    const operation = api.begin(request, "save", empty);
    const write = api.save(request, operation, payload());
    const discarded = expect(write).rejects.toMatchObject({ kind: "aborted" });
    await expect(api.state(request)).resolves.toEqual(empty);
    late.resolve(response(saved));
    await discarded;
    const failure = deferred();
    fetcher.mockReturnValueOnce(failure.promise);
    const read = api.state(request);
    const ignored = expect(read).rejects.toMatchObject({ kind: "aborted" });
    api.invalidate();
    failure.reject(new Error("synthetic transport failure"));
    await ignored;
  });

  it("stops a stale recovery before sending its second read", async () => {
    const { api, fetcher } = setup();
    const request = scope();
    const late = deferred();
    fetcher.mockReturnValueOnce(late.promise);
    const operation = api.begin(request, "save", empty);
    const recovery = api.recover(request, operation);
    const ignored = expect(recovery).rejects.toMatchObject({ kind: "aborted" });
    api.invalidate();
    late.resolve(response(saved));
    await ignored;
    expect(fetcher).toHaveBeenCalledTimes(1);
  });

  it("rejects expired and cancelled requests before transport", async () => {
    const { api, fetcher } = setup();
    const request = scope();
    const expired = new Date(Date.now() - 1).toISOString();
    await expect(
      api.state({
        ...request,
        state: { ...request.state, session_expires_at: expired },
      }),
    ).rejects.toMatchObject({ status: 401 });
    await expect(
      api.state({ ...request, signal: AbortSignal.abort() }),
    ).rejects.toMatchObject({ kind: "aborted" });
    expect(fetcher).not.toHaveBeenCalled();
  });
});

describe("university account errors", () => {
  it.each([
    [401, "session_invalid", "reauthenticate"],
    [409, "session_context_mismatch", "reauthenticate"],
    [409, "unknown", "reauthenticate"],
    [409, "university_account_revision_conflict", "revision-conflict"],
    [409, "operation_id_conflict", "operation-conflict"],
    [409, "registration_step_conflict", "step-conflict"],
    [403, "university_consent_required", "consent-required"],
    [403, "origin_not_allowed", "blocked"],
    [422, "validation_error", "invalid-request"],
    [503, "registration_disabled", "blocked"],
    [503, "credential_encryption_unavailable", "unavailable"],
    [503, "dependency_unavailable", "unavailable"],
    [500, "internal_error", "unexpected"],
  ] as const)("maps %i %s to %s", (status, code, expected) => {
    expect(
      classifyUniversityAccountFailure(
        new ApiFailure("http", status, {
          code,
          message: "Synthetic message",
          request_id: "synthetic",
        }),
      ),
    ).toBe(expected);
  });

  it("separates network, stale and invalid responses", () => {
    expect(classifyUniversityAccountFailure(new ApiFailure("network"))).toBe(
      "network",
    );
    expect(classifyUniversityAccountFailure(new ApiFailure("aborted"))).toBe(
      "discard",
    );
    expect(
      classifyUniversityAccountFailure(new ApiFailure("invalid-response")),
    ).toBe("reauthenticate");
  });
});
