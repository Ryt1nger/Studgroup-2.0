import { describe, expect, it, vi } from "vitest";
import { ApiFailure, createApiClient } from "../../../shared/api/client";
import type { RegistrationState } from "../api";
import type { AcademicRequest } from "./api";
import {
  accountIssue,
  createAcademicIntegration,
  groupIssue,
} from "./integration";
import type {
  ConsentDocuments,
  UniversityAccount,
} from "./universityAccountApi";

const operationId = "00000000-0000-4000-8000-000000000004";
const catalog = { institutions: [{ id: "ranepa", name: "РАНХиГС" }] };
const docs: ConsentDocuments = {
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
const empty: UniversityAccount = {
  revision: 0,
  credentials_status: "not_saved",
  verification_status: "not_verified",
  storage_consent_status: "required",
  access_consent_status: "required",
};
const saved: UniversityAccount = {
  revision: 1,
  credentials_status: "saved",
  verification_status: "not_verified",
  storage_consent_status: "accepted",
  access_consent_status: "accepted",
};

function scope(step: RegistrationState["next_step"]): AcademicRequest {
  const hasGroup = step === "university_account" || step === "bot_connection";
  return {
    signal: new AbortController().signal,
    state: {
      user_id: "00000000-0000-4000-8000-000000000001",
      registration_session_id: "00000000-0000-4000-8000-000000000002",
      display_name: step === "display_name" ? null : "Synthetic",
      next_step: step,
      academic_group: hasGroup
        ? {
            id: "00000000-0000-4000-8000-000000000003",
            institution_id: "ranepa",
            group_code: "DEMO",
          }
        : null,
      registration_complete: false,
      access_scope: "registration",
      session_expires_at: new Date(Date.now() + 60_000).toISOString(),
    },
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
  return { fetcher, api: createAcademicIntegration(client, () => operationId) };
}

function input() {
  return {
    login: "synthetic",
    password: "synthetic-password",
    consents: docs.documents.map((doc) => ({
      purpose: doc.purpose,
      version: doc.version,
      document_sha256: doc.document_sha256,
      accepted: true,
    })),
  };
}

describe("academic integration operations", () => {
  it("restores step 2 before requesting the enabled institutions", async () => {
    const { api, fetcher } = setup();
    const request = scope("academic_group");
    fetcher
      .mockResolvedValueOnce(response(request.state))
      .mockResolvedValueOnce(response(catalog));
    await expect(api.loadGroup(request)).resolves.toEqual({
      registration: request.state,
      catalog,
    });
    const paths = fetcher.mock.calls.map(
      ([url]) => new URL(String(url)).pathname,
    );
    expect(paths).toEqual([
      "/api/registration/state",
      "/api/registration/institutions",
    ]);
  });

  it("restores a saved group even if the catalog is unavailable", async () => {
    const { api, fetcher } = setup();
    const request = scope("academic_group");
    const later = scope("bot_connection").state;
    fetcher.mockResolvedValueOnce(response(later));
    await expect(api.loadGroup(request)).resolves.toEqual({
      registration: later,
      catalog: undefined,
    });
    expect(fetcher).toHaveBeenCalledTimes(1);
  });

  it("loads account status and both documents in order", async () => {
    const { api, fetcher } = setup();
    const request = scope("university_account");
    fetcher
      .mockResolvedValueOnce(response(request.state))
      .mockResolvedValueOnce(response(empty))
      .mockResolvedValueOnce(response(docs));
    await expect(api.loadAccount(request)).resolves.toEqual({
      registration: request.state,
      account: empty,
      documents: docs,
    });
    expect(fetcher).toHaveBeenCalledTimes(3);
  });

  it("saves once and then reads actual registration progress", async () => {
    const { api, fetcher } = setup();
    const request = scope("university_account");
    const later = scope("bot_connection").state;
    fetcher
      .mockResolvedValueOnce(response(saved))
      .mockResolvedValueOnce(response(saved))
      .mockResolvedValueOnce(response(later));
    const operation = api.beginAccount(request, "save", empty);
    const result = await api.saveAccount(request, operation, input());
    expect(result.account.verification_status).toBe("not_verified");
    expect(result.registration.next_step).toBe("bot_connection");
    expect(fetcher.mock.calls.map(([, init]) => init?.method)).toEqual([
      "PUT",
      "GET",
      "GET",
    ]);
  });

  it("recovers a lost write response without replaying the password", async () => {
    const { api, fetcher } = setup();
    const request = scope("university_account");
    const operation = api.beginAccount(request, "save", empty);
    fetcher
      .mockRejectedValueOnce(new Error("synthetic network failure"))
      .mockResolvedValueOnce(response(saved))
      .mockResolvedValueOnce(response(scope("bot_connection").state));
    const failed = api.saveAccount(request, operation, input());
    await expect(failed).rejects.toMatchObject({ kind: "network" });
    await expect(api.recoverAccount(request, operation)).resolves.toMatchObject(
      {
        account: saved,
        revisionChanged: true,
      },
    );
    expect(fetcher.mock.calls.slice(1).every(([, init]) => !init?.body)).toBe(
      true,
    );
  });

  it("discards a stale load before reading the next endpoint", async () => {
    const { api, fetcher } = setup();
    const request = scope("academic_group");
    let complete!: (value: Response) => void;
    fetcher.mockReturnValueOnce(
      new Promise<Response>((resolve) => {
        complete = resolve;
      }),
    );
    const load = api.loadGroup(request);
    const ignored = expect(load).rejects.toMatchObject({ kind: "aborted" });
    api.invalidate();
    complete(response(request.state));
    await ignored;
    expect(fetcher).toHaveBeenCalledTimes(1);
  });
});

describe("academic view issues", () => {
  function failure(status: number, code: string) {
    return new ApiFailure("http", status, {
      code,
      message: "Synthetic server message",
      request_id: "synthetic",
    });
  }

  it("distinguishes code validation, business conflicts and session errors", () => {
    const badGroup = failure(422, "academic_group_code_invalid");
    const conflict = failure(409, "registration_step_conflict");
    const context = failure(409, "session_context_mismatch");
    expect(groupIssue(badGroup, true)).toMatchObject({
      action: "edit",
      field: "group",
    });
    expect(groupIssue(conflict, true)?.action).toBe("recover");
    expect(accountIssue(context, true)?.action).toBe("reauthenticate");
    expect(
      accountIssue(failure(409, "university_account_revision_conflict"), true)
        ?.action,
    ).toBe("recover");
    expect(
      accountIssue(failure(403, "university_consent_required"), true)?.action,
    ).toBe("reload");
  });

  it("requires a read after an uncertain mutation, not automatic retry", () => {
    const network = new ApiFailure("network");
    expect(accountIssue(network, true)?.action).toBe("recover");
    expect(accountIssue(network, false)?.action).toBe("reload");
    const unavailable = failure(503, "dependency_unavailable");
    expect(groupIssue(unavailable, true)?.action).toBe("recover");
    expect(accountIssue(new ApiFailure("aborted"), true)).toBeUndefined();
  });
});

describe("confirmed-state fast path", () => {
  function fastSetup() {
    const fetcher = vi.fn<typeof fetch>();
    const client = createApiClient(
      new URL("https://example.test/api/"),
      fetcher,
      () => true,
    );
    return {
      fetcher,
      api: createAcademicIntegration(client, () => operationId, true),
    };
  }

  it("warms the catalog at launch and reuses it after a confirmed name write", async () => {
    const { api, fetcher } = fastSetup();
    const first = scope("display_name");
    fetcher.mockResolvedValueOnce(response(catalog));
    await api.loadGroup(first, true);
    api.invalidate();
    const next = {
      ...first,
      state: {
        ...first.state,
        display_name: "Synthetic",
        next_step: "academic_group" as const,
      },
    };
    expect(await api.loadGroup(next)).toEqual({
      registration: next.state,
      catalog,
    });
    expect(fetcher).toHaveBeenCalledTimes(1);
    const other = {
      ...next,
      state: {
        ...next.state,
        registration_session_id: "00000000-0000-4000-8000-000000000005",
      },
    };
    fetcher.mockResolvedValueOnce(response(catalog));
    await api.loadGroup(other);
    expect(fetcher).toHaveBeenCalledTimes(2);
  });

  it("loads both authorized LK form resources concurrently without another state read", async () => {
    const { api, fetcher } = fastSetup();
    const request = scope("university_account");
    let finish!: (value: Response) => void;
    fetcher.mockReturnValueOnce(
      new Promise<Response>((resolve) => {
        finish = resolve;
      }),
    );
    fetcher.mockResolvedValueOnce(response(docs));
    const pending = api.loadAccount(request);
    expect(fetcher).toHaveBeenCalledTimes(2);
    finish(response(empty));
    await expect(pending).resolves.toEqual({
      registration: request.state,
      account: empty,
      documents: docs,
    });
  });

  it("uses the successful LK mutation receipt and reads canonical progress once", async () => {
    const { api, fetcher } = fastSetup();
    const request = scope("university_account");
    const later = scope("bot_connection").state;
    fetcher
      .mockResolvedValueOnce(response(saved))
      .mockResolvedValueOnce(response(later));
    const result = await api.saveAccount(
      request,
      api.beginAccount(request, "save", empty),
      input(),
    );
    expect(result.registration).toEqual(later);
    expect(result.account).toEqual(saved);
    expect(fetcher).toHaveBeenCalledTimes(2);
  });

  it("bounds a stalled document read without invalidating the host operation", async () => {
    vi.useFakeTimers();
    try {
      const { api, fetcher } = fastSetup();
      const request = scope("university_account");
      fetcher
        .mockResolvedValueOnce(response(empty))
        .mockImplementationOnce(
          (_url, init) =>
            new Promise<Response>((_, reject) =>
              init?.signal?.addEventListener("abort", () =>
                reject(new Error("timeout")),
              ),
            ),
        );
      const pending = expect(api.loadAccount(request)).rejects.toMatchObject({
        kind: "network",
      });
      await vi.advanceTimersByTimeAsync(6000);
      await pending;
      expect(request.signal.aborted).toBe(false);
    } finally {
      vi.useRealTimers();
    }
  });

  it("scopes the recovery GET to the original save and never sends its body", async () => {
    const { api, fetcher } = fastSetup();
    const request = scope("university_account");
    const operation = api.beginAccount(request, "save", empty);
    fetcher
      .mockResolvedValueOnce(response(saved))
      .mockResolvedValueOnce(response(scope("bot_connection").state));
    await api.recoverAccount(request, operation, true);
    const init = fetcher.mock.calls[0]?.[1];
    expect(new Headers(init?.headers).get("X-Operation-ID")).toBe(
      operation.operation_id,
    );
    expect(init?.method).toBe("GET");
    expect(init?.body).toBeUndefined();
  });
});
