import { afterEach, expect, it, vi } from "vitest";
import { ApiFailure, createApiClient } from "../../shared/api/client";
import { decodeState, type RegistrationState } from "./api";
import type {
  ConsentDocuments,
  UniversityAccount,
} from "./academic/universityAccountApi";
import {
  createRegistrationController,
  type RegistrationView,
} from "./controller";

const state = (): RegistrationState => ({
  user_id: "00000000-0000-4000-8000-000000000001",
  registration_session_id: "00000000-0000-4000-8000-000000000002",
  display_name: null,
  academic_group: null,
  next_step: "display_name",
  registration_complete: false,
  access_scope: "registration",
  session_expires_at: new Date(Date.now() + 60_000).toISOString(),
});

const documents: ConsentDocuments = {
  documents: [
    {
      purpose: "university_account_storage",
      version: "synthetic-storage",
      document_sha256: "a".repeat(64),
      text: "Synthetic storage",
      synthetic: true,
    },
    {
      purpose: "university_account_access",
      version: "synthetic-access",
      document_sha256: "b".repeat(64),
      text: "Synthetic access",
      synthetic: true,
    },
  ],
};
const absent: UniversityAccount = {
  credentials_status: "not_saved",
  verification_status: "not_verified",
  revision: 0,
  storage_consent_status: "required",
  access_consent_status: "required",
};
const stored: UniversityAccount = {
  credentials_status: "saved",
  verification_status: "not_verified",
  revision: 1,
  storage_consent_status: "accepted",
  access_consent_status: "accepted",
};
const group = {
  id: "00000000-0000-4000-8000-000000000003",
  institution_id: "ranepa",
  group_code: "DEMO-01.2",
};
const academicState = (initial: RegistrationState): RegistrationState => ({
  ...initial,
  display_name: "Synthetic",
  next_step: "academic_group",
});
const universityState = (initial: RegistrationState): RegistrationState => ({
  ...academicState(initial),
  next_step: "university_account",
  academic_group: group,
});
function setup() {
  const initial = state();
  const api = {
    authenticate: vi.fn().mockResolvedValue(initial),
    state: vi.fn().mockResolvedValue(initial),
    save: vi.fn(),
    logout: vi.fn().mockResolvedValue({ status: "ok" }),
  };
  const publish = vi.fn<(view: RegistrationView) => void>();
  const groupApi = {
    institutions: vi
      .fn()
      .mockResolvedValue({ institutions: [{ id: "ranepa", name: "РАНХиГС" }] }),
    save: vi.fn(),
    restore: vi.fn(),
    invalidate: vi.fn(),
  };
  const accountApi = {
    state: vi.fn().mockResolvedValue(absent),
    documents: vi.fn().mockResolvedValue(documents),
    begin: vi.fn().mockReturnValue({
      action: "save",
      operation_id: "00000000-0000-4000-8000-000000000004",
      expected_revision: 0,
      userId: initial.user_id,
      sessionId: initial.registration_session_id,
      groupId: group.id,
    }),
    save: vi.fn().mockResolvedValue(stored),
    remove: vi.fn(),
    recover: vi.fn(),
    invalidate: vi.fn(),
  };
  const academic = {
    loadGroup: vi.fn(
      async ({ state: registration }: { state: RegistrationState }) => ({
        registration,
        catalog: await groupApi.institutions(),
      }),
    ),
    saveGroup: groupApi.save,
    loadAccount: vi.fn(
      async ({ state: registration }: { state: RegistrationState }) => ({
        registration,
        account: await accountApi.state(),
        documents,
      }),
    ),
    beginAccount: accountApi.begin,
    saveAccount: accountApi.save,
    removeAccount: accountApi.remove,
    recoverAccount: accountApi.recover,
    invalidate: vi.fn(),
  };
  const transport = vi.fn<typeof fetch>().mockImplementation(
    async () =>
      new Response(
        JSON.stringify({
          shared: {
            status: "queued",
            stage: "waiting",
            attempts: 0,
            error_code: null,
          },
          personal: {
            status: "queued",
            stage: "waiting",
            attempts: 0,
            error_code: null,
          },
          registration_complete: false,
          access_scope: "registration",
          can_complete: false,
          blockers: [
            "university_verification_required",
            "academic_enrollment_required",
          ],
        }),
      ),
  );
  const client = createApiClient(
    new URL("https://studgroup.test/api/"),
    transport,
    () => true,
  );
  return {
    initial,
    api,
    publish,
    academic,
    groupApi,
    account: accountApi,
    transport,
    controller: createRegistrationController(api, publish, {
      academic,
      client,
    }),
  };
}

afterEach(() => vi.useRealTimers());

it("requires a real exchange and matching state before showing the name", async () => {
  const { initial, api, publish, controller } = setup();
  await controller.resume();
  expect(api.state).not.toHaveBeenCalled();
  await controller.authenticate("synthetic-proof");
  expect(api.state).toHaveBeenCalledWith(
    initial.registration_session_id,
    expect.any(AbortSignal),
  );
  expect(publish).toHaveBeenLastCalledWith(
    expect.objectContaining({ kind: "name", initialName: "" }),
  );
  controller.dispose();
});

it("discards late write results when foreground verification detects a different session", async () => {
  const { initial, api, publish, controller } = setup();
  await controller.authenticate("synthetic-proof");
  let finish: (value: RegistrationState) => void = () => {};
  api.save.mockReturnValue(
    new Promise<RegistrationState>((resolve) => {
      finish = resolve;
    }),
  );
  const pending = controller.save("Synthetic");
  const signal = api.save.mock.calls[0]?.[2] as AbortSignal;
  api.state.mockRejectedValueOnce(new ApiFailure("http", 409));
  await controller.resume();
  expect(signal.aborted).toBe(true);
  finish({
    ...initial,
    next_step: "academic_group",
    display_name: "Synthetic",
  });
  await pending;
  expect(publish).toHaveBeenLastCalledWith(
    expect.objectContaining({ kind: "auth-error", retryable: false }),
  );
  expect(api.logout).not.toHaveBeenCalled();
  controller.dispose();
});

it("expires local state, cancels work and never reuses a stale context", async () => {
  vi.useFakeTimers();
  const { api, publish, controller } = setup();
  await controller.authenticate("synthetic-proof");
  vi.advanceTimersByTime(60_001);
  expect(publish).toHaveBeenLastCalledWith(
    expect.objectContaining({ kind: "auth-error", retryable: false }),
  );
  await controller.save("Synthetic");
  await controller.resume();
  expect(api.save).not.toHaveBeenCalled();
  expect(api.state).toHaveBeenCalledTimes(1);
  controller.dispose();
});

it("preserves the unsubmitted draft only after matching session verification", async () => {
  const { api, publish, controller } = setup();
  await controller.authenticate("synthetic-proof");
  controller.editName("  Synthetic draft  ");
  await controller.resume();
  expect(publish).toHaveBeenLastCalledWith(
    expect.objectContaining({
      kind: "name",
      initialName: "  Synthetic draft  ",
    }),
  );
  api.state.mockRejectedValueOnce(new ApiFailure("http", 409));
  await controller.resume();
  expect(publish).toHaveBeenLastCalledWith(
    expect.objectContaining({
      kind: "auth-error",
      retryable: false,
    }),
  );
  await controller.resume();
  expect(api.state).toHaveBeenCalledTimes(3);
  controller.dispose();
});

it("failed logout never restores profile; explicit retry revokes only the same context", async () => {
  const { initial, api, publish, controller } = setup();
  const saved = {
    ...initial,
    next_step: "academic_group",
    display_name: "Synthetic",
  } satisfies RegistrationState;
  api.authenticate.mockResolvedValue(saved);
  api.state.mockResolvedValue(saved);
  await controller.authenticate("synthetic-proof");
  api.logout.mockRejectedValueOnce(new ApiFailure("http", 503));
  await controller.logout();
  expect(publish).toHaveBeenLastCalledWith(
    expect.objectContaining({
      kind: "auth-error",
      retryable: true,
    }),
  );
  await controller.resume();
  expect(api.state).toHaveBeenCalledTimes(1);
  await controller.retry();
  expect(api.logout).toHaveBeenCalledTimes(2);
  expect(api.logout).toHaveBeenLastCalledWith(
    initial.registration_session_id,
    expect.any(AbortSignal),
  );
  expect(publish).toHaveBeenLastCalledWith(
    expect.objectContaining({
      kind: "auth-error",
      retryable: false,
    }),
  );
  controller.dispose();
});

it("decodes required nullable group and restores later progress without name reset", async () => {
  const { initial, api, publish, controller } = setup();
  const group = {
    id: "00000000-0000-4000-8000-000000000003",
    institution_id: "ranepa",
    group_code: "DEMO-01.2",
  };
  const advanced = {
    ...initial,
    display_name: "Synthetic",
    next_step: "university_account",
    academic_group: group,
  } satisfies RegistrationState;
  expect(decodeState(initial).academic_group).toBeNull();
  expect(decodeState(advanced)).toEqual(advanced);
  expect(() => decodeState({ ...advanced, academic_group: null })).toThrow();
  expect(() => decodeState({ ...initial, academic_group: group })).toThrow();
  expect(() =>
    decodeState({ ...initial, academic_group: undefined }),
  ).toThrow();
  api.authenticate.mockResolvedValue(advanced);
  api.state.mockResolvedValue(advanced);
  await controller.authenticate("synthetic-proof");
  expect(publish).toHaveBeenLastCalledWith(
    expect.objectContaining({
      kind: "account",
      registration: advanced,
      documents,
    }),
  );
  controller.dispose();
});

it("loads server catalog and persists only the server-selected group", async () => {
  const { initial, api, academic, publish, controller } = setup();
  const first = academicState(initial);
  api.authenticate.mockResolvedValue(first);
  api.state.mockResolvedValue(first);
  await controller.authenticate("synthetic");
  controller.editGroup(" DEMO-01.2 ");
  await controller.resume();
  expect(publish).toHaveBeenLastCalledWith(
    expect.objectContaining({ kind: "group", initialGroup: " DEMO-01.2 " }),
  );
  academic.saveGroup.mockResolvedValue(universityState(initial));
  await controller.saveGroup({
    institution_id: "ranepa",
    group_code: " DEMO-01.2 ",
  });
  expect(academic.saveGroup).toHaveBeenCalledWith(
    expect.objectContaining({ state: first }),
    { institution_id: "ranepa", group_code: " DEMO-01.2 " },
  );
  expect(publish).toHaveBeenLastCalledWith(
    expect.objectContaining({ kind: "account", documents }),
  );
  controller.dispose();
});

it("closed catalog never exposes a hardcoded selection", async () => {
  const { initial, api, academic, groupApi, publish, controller } = setup();
  api.authenticate.mockResolvedValue(academicState(initial));
  api.state.mockResolvedValue(academicState(initial));
  groupApi.institutions.mockResolvedValue({ institutions: [] });
  await controller.authenticate("synthetic");
  expect(publish).toHaveBeenLastCalledWith(
    expect.objectContaining({ kind: "group", catalog: { institutions: [] } }),
  );
  await controller.saveGroup({ institution_id: "ranepa", group_code: "DEMO" });
  expect(academic.saveGroup).not.toHaveBeenCalled();
  controller.dispose();
});

it("does not grant access after saved credentials; reads canonical preparation", async () => {
  const { initial, api, account, publish, controller } = setup();
  const first = universityState(initial);
  const next = {
    ...first,
    next_step: "bot_connection",
  } satisfies RegistrationState;
  api.authenticate.mockResolvedValue(first);
  api.state.mockResolvedValue(first);
  await controller.authenticate("synthetic");
  publish.mockClear();
  account.save.mockResolvedValueOnce({
    account: stored,
    registration: next,
    revisionChanged: true,
  });
  await controller.saveAccount({
    login: "synthetic-login",
    password: "synthetic-secret",
    consents: [],
  });
  expect(account.save).toHaveBeenCalledTimes(1);
  expect(publish.mock.calls.map(([v]) => v.kind)).not.toContain("loading");
  expect(publish).toHaveBeenLastCalledWith(
    expect.objectContaining({
      kind: "completion",
      state: expect.objectContaining({ kind: "preparing", canComplete: false }),
    }),
  );
  expect(
    publish.mock.calls.some(([view]) =>
      JSON.stringify(view).includes("synthetic-secret"),
    ),
  ).toBe(false);
  controller.dispose();
});
it("ambiguous LK write re-reads state without replay", async () => {
  const { initial, api, account, publish, controller } = setup();
  const first = universityState(initial);
  api.authenticate.mockResolvedValue(first);
  api.state.mockResolvedValue(first);
  account.save.mockRejectedValueOnce(new ApiFailure("network"));
  account.recover.mockResolvedValue({
    account: absent,
    registration: first,
    revisionChanged: false,
  });
  await controller.authenticate("synthetic");
  await controller.saveAccount({
    login: "synthetic-login",
    password: "synthetic-secret",
    consents: [],
  });
  expect(account.save).toHaveBeenCalledTimes(1);
  expect(account.recover).toHaveBeenCalledTimes(1);
  expect(publish).toHaveBeenLastCalledWith(
    expect.objectContaining({
      kind: "account",
      issue: expect.objectContaining({ action: "recover" }),
      submitting: false,
    }),
  );
  await controller.resume();
  expect(account.save).toHaveBeenCalledTimes(1);
  controller.dispose();
});
it("durable completion without current product admission never opens home", async () => {
  const { initial, api, publish, controller } = setup();
  const completed = {
    ...universityState(initial),
    next_step: "completed",
    registration_complete: true,
  } satisfies RegistrationState;
  api.authenticate.mockResolvedValue(completed);
  api.state.mockResolvedValue(completed);
  await controller.authenticate("synthetic");
  expect(publish).toHaveBeenLastCalledWith(
    expect.objectContaining({
      kind: "completion",
      state: expect.objectContaining({ kind: "preparing" }),
    }),
  );
  expect(publish.mock.calls.some(([view]) => view.kind === "home")).toBe(false);
  controller.dispose();
});
it("fresh proof restores home only with matching current preparation admission", async () => {
  const { initial, api, publish, transport, controller } = setup();
  const completed = {
    ...universityState(initial),
    next_step: "completed",
    registration_complete: true,
    access_scope: "product",
  } satisfies RegistrationState;
  const job = {
    status: "succeeded",
    stage: "done",
    attempts: 1,
    error_code: null,
  };
  transport.mockResolvedValueOnce(
    new Response(
      JSON.stringify({
        shared: job,
        personal: job,
        registration_complete: true,
        access_scope: "product",
        can_complete: true,
        blockers: [],
      }),
    ),
  );
  api.authenticate.mockResolvedValue(completed);
  api.state.mockResolvedValue(completed);
  await controller.authenticate("synthetic");
  expect(publish).toHaveBeenLastCalledWith({ kind: "home" });
  api.state.mockResolvedValue({ ...completed, access_scope: "registration" });
  await controller.resume();
  expect(publish).toHaveBeenLastCalledWith(
    expect.objectContaining({
      kind: "completion",
      state: expect.objectContaining({ kind: "preparing" }),
    }),
  );
  controller.dispose();
});

it("keeps each form mounted while the next form loads and ignores duplicate submissions", async () => {
  const { initial, api, academic, groupApi, publish, controller } = setup();
  await controller.authenticate("synthetic");
  publish.mockClear();
  let resolveCatalog!: (value: {
    institutions: { id: string; name: string }[];
  }) => void;
  groupApi.institutions.mockImplementationOnce(
    () =>
      new Promise((resolve) => {
        resolveCatalog = resolve;
      }),
  );
  api.save.mockResolvedValue(academicState(initial));
  const pending = controller.save("Synthetic");
  await controller.save("Synthetic");
  expect(api.save).toHaveBeenCalledTimes(1);
  expect(publish.mock.calls.map(([v]) => v.kind)).toEqual(["name"]);
  resolveCatalog({ institutions: [{ id: "ranepa", name: "РАНХиГС" }] });
  await pending;
  academic.saveGroup.mockResolvedValue(universityState(initial));
  await controller.saveGroup({ institution_id: "ranepa", group_code: "DEMO" });
  expect(publish.mock.calls.map(([v]) => v.kind)).toEqual([
    "name",
    "group",
    "group",
    "account",
  ]);
  publish.mockClear();
  api.state.mockResolvedValue(universityState(initial));
  await controller.resume();
  expect(publish.mock.calls.map(([v]) => v.kind)).toEqual(["account"]);
  controller.dispose();
});

it("client launch exchanges signed data without pretending to accept test consent", async () => {
  const { api, academic, publish, controller: unused } = setup();
  unused.dispose();
  const client = createApiClient(
    new URL("https://studgroup.test/api/"),
    vi.fn(),
    () => true,
  );
  const controller = createRegistrationController(api, publish, {
    academic,
    client,
    clientLaunch: true,
  });
  await Promise.all([
    controller.authenticate("signed"),
    controller.authenticate("signed"),
  ]);
  expect(api.authenticate).toHaveBeenCalledOnce();
  expect(api.authenticate.mock.calls[0]?.[0]).toEqual({ init_data: "signed" });
  expect(publish.mock.calls.map(([view]) => view.kind)).toEqual(["name"]);
  controller.dispose();
});

it("shows bot installation before waiting indefinitely for either source on client launch", async () => {
  const { initial, api, academic, publish, controller: unused } = setup();
  unused.dispose();
  const next = {
    ...universityState(initial),
    next_step: "bot_connection",
  } satisfies RegistrationState;
  api.authenticate.mockResolvedValue(next);
  api.state.mockResolvedValue(next);
  let verified = false;
  const transport = vi.fn<typeof fetch>().mockImplementation(async (url) => {
    const chat = String(url).endsWith("/telegram-connection");
    const waiting = {
      status: "queued",
      stage: "waiting",
      attempts: 0,
      error_code: null,
    };
    return Response.json(
      chat
        ? {
            group_id: group.id,
            mode: verified ? "verify" : "install",
            status: verified ? "verified" : "not_started",
            action: verified ? "none" : "install",
            verified_at: verified ? new Date().toISOString() : null,
            attempt_expires_at: null,
            candidate: null,
            registration_complete: false,
            access_scope: "registration",
          }
        : {
            shared: waiting,
            personal: waiting,
            registration_complete: false,
            access_scope: "registration",
            can_complete: false,
            blockers: [
              "telegram_membership_required",
              "university_verification_required",
              "public_data_pending",
              "personal_data_pending",
            ],
          },
    );
  });
  const client = createApiClient(
    new URL("https://studgroup.test/api/"),
    transport,
    () => true,
  );
  const c = createRegistrationController(api, publish, {
    client,
    academic,
    clientLaunch: true,
  });
  await c.authenticate("signed");
  expect(publish).toHaveBeenLastCalledWith(
    expect.objectContaining({
      state: expect.objectContaining({ kind: "install" }),
    }),
  );
  expect(transport).toHaveBeenCalledOnce();
  verified = true;
  await c.resume();
  await c.poll();
  await c.continueCompletion();
  expect(publish).toHaveBeenLastCalledWith(
    expect.objectContaining({
      state: expect.objectContaining({
        kind: "preparing",
        telegram: "done",
        failed: false,
        canComplete: false,
      }),
    }),
  );
  expect(
    transport.mock.calls.some(([url]) => String(url).endsWith("/complete")),
  ).toBe(false);
  expect(publish.mock.calls.every(([view]) => view.kind === "completion")).toBe(
    true,
  );
  const before = transport.mock.calls.length;
  await c.back();
  expect(publish.mock.lastCall?.[0]).toMatchObject({
    state: { kind: "membership" },
  });
  expect(transport.mock.calls).toHaveLength(before);
  await c.resumeFromHost();
  expect(publish.mock.lastCall?.[0]).toMatchObject({
    state: { kind: "membership" },
  });
  await c.connectionIntent("check");
  expect(publish.mock.lastCall?.[0]).toMatchObject({
    state: { kind: "preparing", telegram: "done" },
  });
  expect(academic.saveGroup).not.toHaveBeenCalled();
  expect(academic.saveAccount).not.toHaveBeenCalled();
  c.dispose();
});

it("opens the prepared group form before the name write resolves, without sending dependent writes", async () => {
  const { initial, api, academic, publish, controller: unused } = setup();
  unused.dispose();
  const client = createApiClient(
    new URL("https://studgroup.test/api/"),
    vi.fn(),
    () => true,
  );
  const controller = createRegistrationController(api, publish, {
    academic,
    client,
    clientLaunch: true,
  });
  await controller.authenticate("signed");
  let finish!: (value: RegistrationState) => void;
  api.save.mockReturnValueOnce(
    new Promise<RegistrationState>((resolve) => {
      finish = resolve;
    }),
  );
  const write = controller.save("Synthetic");
  expect(publish).toHaveBeenLastCalledWith(
    expect.objectContaining({
      kind: "group",
      pendingPrevious: true,
      registration: initial,
    }),
  );
  await controller.saveGroup({ institution_id: "ranepa", group_code: "DEMO" });
  expect(academic.saveGroup).not.toHaveBeenCalled();
  controller.editGroup("DEMO");
  finish(academicState(initial));
  await write;
  expect(publish).toHaveBeenLastCalledWith(
    expect.objectContaining({
      kind: "group",
      initialGroup: "DEMO",
      submitting: false,
    }),
  );
  controller.dispose();
});

it("opens the LK draft before the group write resolves and blocks credential submission", async () => {
  const { initial, api, academic, publish, controller: unused } = setup();
  unused.dispose();
  const client = createApiClient(
    new URL("https://studgroup.test/api/"),
    vi.fn(),
    () => true,
  );
  const controller = createRegistrationController(api, publish, {
    academic,
    client,
    clientLaunch: true,
  });
  const named = academicState(initial);
  api.authenticate.mockResolvedValue(named);
  api.state.mockResolvedValue(named);
  await controller.authenticate("signed");
  let finish!: (value: RegistrationState) => void;
  academic.saveGroup.mockReturnValueOnce(
    new Promise<RegistrationState>((resolve) => {
      finish = resolve;
    }),
  );
  const pending = controller.saveGroup({
    institution_id: "ranepa",
    group_code: group.group_code,
  });
  const draft = publish.mock.lastCall?.[0];
  expect(draft).toMatchObject({
    kind: "account",
    registration: named,
    pendingPrevious: true,
    draftEntry: true,
  });
  await controller.saveAccount({
    login: "synthetic",
    password: "synthetic",
    consents: [],
  });
  expect(academic.saveAccount).not.toHaveBeenCalled();
  finish(universityState(initial));
  await pending;
  expect(publish.mock.lastCall?.[0]).toMatchObject({
    kind: "account",
    registration: universityState(initial),
    account: absent,
    documents,
    draftEntry: true,
  });
  const ready = publish.mock.lastCall?.[0];
  expect(
    ready?.kind === "account" &&
      draft?.kind === "account" &&
      ready.contextKey === draft.contextKey,
  ).toBe(true);
  controller.dispose();
});

it("goes back before the profile response and ignores its late navigation", async () => {
  const { initial, api, academic, publish, transport } = setup();
  const client = createApiClient(
    new URL("https://studgroup.test/api/"),
    transport,
    () => true,
  );
  const c = createRegistrationController(api, publish, {
    client,
    academic,
    clientLaunch: true,
  });
  await c.authenticate("signed");
  let done!: (state: RegistrationState) => void;
  api.save.mockReturnValueOnce(
    new Promise<RegistrationState>((resolve) => {
      done = resolve;
    }),
  );
  const pending = c.save("Synthetic");
  await c.back();
  expect(publish.mock.lastCall?.[0]).toMatchObject({
    kind: "name",
    initialName: "Synthetic",
  });
  c.editName("Edited");
  done(academicState(initial));
  await pending;
  expect(publish.mock.lastCall?.[0].kind).toBe("name");
  await c.save("Synthetic");
  expect(publish.mock.lastCall?.[0].kind).toBe("group");
  expect(api.save).toHaveBeenCalledOnce();
  c.dispose();
});

it("returns to the masked account draft and shows preparation before a delayed bot check", async () => {
  const { initial, api, academic, publish, transport } = setup();
  const before = universityState(initial);
  const after = {
    ...before,
    next_step: "bot_connection",
  } satisfies RegistrationState;
  api.authenticate.mockResolvedValue(before);
  api.state.mockResolvedValue(before);
  const client = createApiClient(
    new URL("https://studgroup.test/api/"),
    transport,
    () => true,
  );
  const c = createRegistrationController(api, publish, {
    client,
    academic,
    clientLaunch: true,
  });
  await c.authenticate("signed");
  const input = { login: "test-user", password: "test-password", consents: [] };
  const install = {
    group_id: group.id,
    mode: "install",
    status: "not_started",
    action: "install",
    candidate: null,
    attempt_expires_at: null,
    verified_at: null,
    registration_complete: false,
    access_scope: "registration",
  };
  transport.mockResolvedValueOnce(Response.json(install));
  academic.saveAccount.mockResolvedValueOnce({
    account: stored,
    registration: after,
  });
  const save = c.saveAccount(input);
  expect(publish.mock.lastCall?.[0]).toMatchObject({
    kind: "completion",
    state: { kind: "install" },
  });
  await save;
  await c.back();
  expect(publish.mock.lastCall?.[0].kind).toBe("account");
  expect(c.savedFields()).toEqual({
    login: input.login,
    password: input.password,
  });
  expect(JSON.stringify(publish.mock.calls)).not.toContain(input.password);
  api.state.mockResolvedValue(after);
  transport.mockResolvedValueOnce(Response.json(install));
  await c.continueAccount();
  let resolve!: (value: Response) => void;
  transport.mockReturnValueOnce(
    new Promise<Response>((r) => {
      resolve = r;
    }),
  );
  const check = c.connectionIntent("check");
  expect(publish.mock.lastCall?.[0]).toMatchObject({
    state: { kind: "preparing", telegram: "running", canComplete: false },
  });
  resolve(
    Response.json({
      ...install,
      status: "awaiting_bot",
      action: "await_bot",
      attempt_expires_at: new Date(Date.now() + 60000).toISOString(),
    }),
  );
  await check;
  expect(publish.mock.lastCall?.[0]).toMatchObject({
    state: { kind: "preparing", telegram: "running" },
  });
  await c.back();
  expect(publish.mock.lastCall?.[0]).toMatchObject({
    state: { kind: "install" },
  });
  await c.back();
  expect(c.savedFields()?.login).toBe(input.login);
  await c.back();
  expect(publish.mock.lastCall?.[0]).toMatchObject({
    kind: "group",
    initialGroup: group.group_code,
  });
  await c.saveGroup({
    institution_id: group.institution_id,
    group_code: group.group_code,
  });
  expect(publish.mock.lastCall?.[0].kind).toBe("account");
  expect(c.savedFields()?.password).toBe(input.password);
  expect(academic.saveGroup).not.toHaveBeenCalled();
  expect(academic.saveAccount).toHaveBeenCalledOnce();
  c.dispose();
  expect(c.savedFields()).toBeUndefined();
});

it.each(["ready", "waiting", "check", "back"])(
  "keeps the Telegram chooser separate from preparation (%s)",
  async (scenario) => {
    const { initial, api, academic, publish, transport } = setup();
    const next = {
      ...universityState(initial),
      next_step: "bot_connection",
    } satisfies RegistrationState;
    api.authenticate.mockResolvedValue(next);
    api.state.mockResolvedValue(next);
    const install = {
      group_id: group.id,
      mode: "install",
      status: "not_started",
      action: "install",
      candidate: null,
      attempt_expires_at: null,
      verified_at: null,
      registration_complete: false,
      access_scope: "registration",
    } as const;
    const expires = new Date(Date.now() + 60000).toISOString();
    const pending = {
      ...install,
      status: "awaiting_bot",
      action: "await_bot",
      attempt_expires_at: expires,
    } as const;
    const client = createApiClient(
      new URL("https://studgroup.test/api/"),
      transport,
      () => true,
    );
    const openLink = vi.fn();
    const completion = await import("./completion/api");
    const chat = completion.createCompletionApi(client, {
      groupId: group.id,
      sessionId: initial.registration_session_id,
    });
    const factory = vi
      .spyOn(completion, "createCompletionApi")
      .mockReturnValue(chat);
    const url =
      "https://t.me/StudyBot?startgroup=" +
      "x".repeat(43) +
      "&admin=manage_chat";
    const issued = {
      connection: pending,
      expires_at: expires,
      launch_url: url,
    };
    let resolve!: (value: typeof issued) => void;
    const issue = vi.spyOn(chat, "issue").mockImplementation(
      () =>
        new Promise<typeof issued>((done) => {
          resolve = done;
        }),
    );
    vi.spyOn(chat, "read")
      .mockResolvedValueOnce(install)
      .mockResolvedValue(pending);
    const c = createRegistrationController(api, publish, {
      client,
      academic,
      clientLaunch: true,
      openLink,
    });
    try {
      await c.authenticate("signed");
      if (scenario === "ready") {
        resolve(issued);
        await Promise.resolve();
      }
      const opening = c.connectionIntent("open");
      expect(publish.mock.lastCall?.[0]).toMatchObject({
        kind: "completion",
        state: { kind: "install" },
      });
      expect(
        publish.mock.calls.some(
          ([v]) => v.kind === "completion" && v.state.kind === "preparing",
        ),
      ).toBe(false);
      if (scenario === "check") await c.connectionIntent("check");
      if (scenario === "back") await c.back();
      resolve(issued);
      await opening;
      expect(issue).toHaveBeenCalledOnce();
      if (scenario === "check") {
        const partial = {
          shared: {
            status: "succeeded",
            stage: "done",
            attempts: 1,
            error_code: null,
          },
          personal: {
            status: "running",
            stage: "collecting",
            attempts: 1,
            error_code: null,
          },
          registration_complete: false,
          access_scope: "registration",
          can_complete: false,
          blockers: [
            "telegram_membership_required",
            "academic_enrollment_required",
          ],
        };
        transport.mockResolvedValueOnce(Response.json(partial));
        await c.poll();
        const expected = {
          kind: "preparing",
          telegram: "running",
          canComplete: false,
          rows: {
            "group-schedule": "done",
            "personal-schedule": "running",
            admission: "pending",
          },
        };
        expect(publish.mock.lastCall?.[0]).toMatchObject({ state: expected });
        transport
          .mockResolvedValueOnce(Response.json({}, { status: 503 }))
          .mockResolvedValueOnce(Response.json({}, { status: 503 }));
        await c.poll();
        expect(publish.mock.lastCall?.[0]).toMatchObject({
          state: { ...expected, offline: true, serviceUnavailable: true },
        });
        transport.mockRejectedValueOnce(new TypeError("fetch failed"));
        await c.poll();
        expect(publish.mock.lastCall?.[0]).toMatchObject({
          state: { ...expected, offline: true },
        });
        transport.mockResolvedValueOnce(
          Response.json({
            ...partial,
            personal: {
              ...partial.personal,
              status: "failed",
              stage: "done",
              error_code: "lk_session_expired",
            },
          }),
        );
        await c.poll();
        expect(publish.mock.lastCall?.[0]).toMatchObject({
          state: {
            failed: true,
            canComplete: false,
            rows: { "group-schedule": "done", "personal-schedule": "error" },
          },
        });
        expect(issue).toHaveBeenCalledOnce();
      }
      if (scenario === "check" || scenario === "back") {
        expect(openLink).not.toHaveBeenCalled();
        expect(publish.mock.lastCall?.[0]).toMatchObject(
          scenario === "back"
            ? { kind: "account" }
            : { kind: "completion", state: { kind: "preparing" } },
        );
      } else {
        expect(openLink).toHaveBeenCalledExactlyOnceWith(url);
        expect(publish.mock.lastCall?.[0]).toMatchObject({
          state: { kind: "install" },
        });
      }
    } finally {
      c.dispose();
      factory.mockRestore();
    }
  },
);

it("queues opening while the account write settles without navigating to preparation", async () => {
  const { initial, api, academic, publish, transport } = setup();
  const current = universityState(initial);
  api.authenticate.mockResolvedValue(current);
  api.state.mockResolvedValue(current);
  const client = createApiClient(
    new URL("https://studgroup.test/api/"),
    transport,
    () => true,
  );
  const c = createRegistrationController(api, publish, {
    client,
    academic,
    clientLaunch: true,
    openLink: vi.fn(),
  });
  try {
    await c.authenticate("signed");
    let finish!: () => void;
    academic.saveAccount.mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          finish = () =>
            resolve({
              account: stored,
              registration: { ...current, next_step: "bot_connection" },
            });
        }),
    );
    const saving = c.saveAccount({
      login: "synthetic",
      password: "synthetic",
      consents: [],
    });
    await c.connectionIntent("open");
    expect(publish.mock.lastCall?.[0]).toMatchObject({
      kind: "completion",
      state: { kind: "install", opening: true },
    });
    await c.back();
    finish();
    await saving;
    expect(publish.mock.lastCall?.[0].kind).toBe("account");
    expect(transport).not.toHaveBeenCalled();
  } finally {
    c.dispose();
  }
});

it("opens a committed installation link before the registration refresh returns", async () => {
  const { initial, api, academic, publish, transport } = setup();
  const current = universityState(initial);
  api.authenticate.mockResolvedValue(current);
  api.state.mockResolvedValue(current);
  const client = createApiClient(
    new URL("https://studgroup.test/api/"),
    transport,
    () => true,
  );
  const openLink = vi.fn();
  const completion = await import("./completion/api");
  const chat = completion.createCompletionApi(client, {
    groupId: group.id,
    sessionId: initial.registration_session_id,
  });
  const factory = vi
    .spyOn(completion, "createCompletionApi")
    .mockReturnValue(chat);
  const expires = new Date(Date.now() + 60000).toISOString();
  const url =
    "https://t.me/StudyBot?startgroup=" + "x".repeat(43) + "&admin=manage_chat";
  const issue = vi.spyOn(chat, "issue").mockResolvedValue({
    connection: {
      group_id: group.id,
      mode: "install",
      status: "awaiting_bot",
      action: "await_bot",
      candidate: null,
      attempt_expires_at: expires,
      verified_at: null,
      registration_complete: false,
      access_scope: "registration",
    },
    expires_at: expires,
    launch_url: url,
  });
  const c = createRegistrationController(api, publish, {
    client,
    academic,
    clientLaunch: true,
    openLink,
  });
  try {
    await c.authenticate("signed");
    let finish!: () => void;
    academic.saveAccount.mockImplementationOnce(
      (_scope, _operation, _input, committed) => {
        committed();
        return new Promise((resolve) => {
          finish = () =>
            resolve({
              account: stored,
              registration: { ...current, next_step: "bot_connection" },
            });
        });
      },
    );
    const saving = c.saveAccount({
      login: "synthetic",
      password: "synthetic",
      consents: [],
    });
    await Promise.resolve();
    expect(issue).toHaveBeenCalledOnce();
    void c.connectionIntent("open");
    expect(openLink).toHaveBeenCalledExactlyOnceWith(url);
    await c.back();
    finish();
    await saving;
    expect(c.savedFields()?.login).toBe("synthetic");
    c.editLogin("edited");
    expect(c.loginDraft()).toBe("edited");
    c.dispose();
    expect(c.loginDraft()).toBeUndefined();
  } finally {
    c.dispose();
    factory.mockRestore();
  }
});

it("returns to step three when the login worker confirms rejected credentials", async () => {
  const { initial, api, account, publish, controller, transport } = setup();
  const next = {
    ...universityState(initial),
    next_step: "preparation",
  } satisfies RegistrationState;
  api.authenticate.mockResolvedValue(next);
  api.state.mockResolvedValue(next);
  account.state.mockResolvedValue(stored);
  transport.mockImplementation(
    async () =>
      new Response(
        JSON.stringify({
          shared: {
            status: "succeeded",
            stage: "done",
            attempts: 1,
            error_code: null,
          },
          personal: {
            status: "failed",
            stage: "done",
            attempts: 1,
            error_code: "credentials_rejected",
          },
          registration_complete: false,
          access_scope: "registration",
          can_complete: false,
          blockers: [
            "university_verification_required",
            "personal_data_pending",
          ],
        }),
      ),
  );
  await controller.authenticate("synthetic");
  expect(publish).toHaveBeenLastCalledWith(
    expect.objectContaining({
      kind: "account",
      issue: expect.objectContaining({ field: "credentials", action: "edit" }),
    }),
  );
  expect(account.save).not.toHaveBeenCalled();
  controller.dispose();
});

it.each(["committed", "late", "offline", "unchanged", "session"])(
  "reconciles an ambiguous client save without replay (%s)",
  async (scenario) => {
    vi.useFakeTimers();
    const { initial, api, academic, publish, account, transport } = setup();
    const before = universityState(initial);
    const after = { ...before, next_step: "bot_connection" as const };
    api.authenticate.mockResolvedValue(before);
    api.state.mockResolvedValue(before);
    const client = createApiClient(
      new URL("https://studgroup.test/api/"),
      transport,
      () => true,
    );
    const c = createRegistrationController(api, publish, {
      client,
      academic,
      clientLaunch: true,
    });
    try {
      await c.authenticate("signed");
      account.save.mockRejectedValueOnce(new ApiFailure("network"));
      if (scenario === "offline")
        account.recover.mockRejectedValueOnce(new ApiFailure("offline"));
      if (scenario === "late")
        account.recover.mockRejectedValueOnce(
          new ApiFailure("http", 409, {
            code: "operation_id_conflict",
            message: "test",
            request_id: "test",
          }),
        );
      account.recover.mockResolvedValue(
        scenario === "unchanged"
          ? { account: absent, registration: before, revisionChanged: false }
          : {
              account: stored,
              registration:
                scenario === "session"
                  ? { ...after, user_id: group.id }
                  : after,
              revisionChanged: true,
            },
      );
      transport.mockResolvedValueOnce(
        Response.json({
          group_id: group.id,
          mode: "install",
          status: "not_started",
          action: "install",
          candidate: null,
          attempt_expires_at: null,
          verified_at: null,
          registration_complete: false,
          access_scope: "registration",
        }),
      );
      const input = {
        login: "draft",
        password: "synthetic-secret",
        consents: [],
      };
      const save = c.saveAccount(input);
      await Promise.all([c.saveAccount(input), c.poll(), c.resumeFromHost()]);
      await vi.advanceTimersByTimeAsync(400);
      await save;
      if (scenario === "offline") {
        expect(publish.mock.lastCall?.[0]).toMatchObject({
          kind: "account",
          submitting: false,
          issue: { action: "reload" },
        });
        expect(c.loginDraft()).toBe(input.login);
        await c.resumeFromHost();
      }
      expect(account.save).toHaveBeenCalledOnce();
      expect(account.begin).toHaveBeenCalledOnce();
      for (const call of account.recover.mock.calls) {
        expect(call[1]).toBe(account.save.mock.calls[0]![1]);
        expect(call[2]).toBe(true);
      }
      if (scenario === "session")
        expect(publish.mock.lastCall?.[0].kind).toBe("auth-error");
      else if (scenario === "unchanged") {
        expect(publish.mock.lastCall?.[0]).toMatchObject({
          kind: "account",
          issue: { action: "edit" },
        });
        expect(c.loginDraft()).toBe(input.login);
        expect(transport).not.toHaveBeenCalled();
      } else
        expect(publish.mock.lastCall?.[0]).toMatchObject({
          kind: "completion",
          state: { kind: "install" },
        });
      expect(JSON.stringify(publish.mock.calls)).not.toContain(input.password);
    } finally {
      c.dispose();
    }
  },
);

it.each(["ready", "suspend", "timeout", "wrong-session", "expired"])(
  "does not rotate a committed link on a lost state GET (%s)",
  async (scenario) => {
    vi.useFakeTimers();
    const { initial, api, academic, publish, account, transport } = setup();
    const before = universityState(initial);
    const after = { ...before, next_step: "bot_connection" as const };
    api.authenticate.mockResolvedValue(before);
    api.state.mockResolvedValueOnce(before).mockResolvedValue(after);
    const client = createApiClient(
      new URL("https://studgroup.test/api/"),
      transport,
      () => true,
    );
    const completion = await import("./completion/api");
    const chat = completion.createCompletionApi(client, {
      groupId: group.id,
      sessionId: initial.registration_session_id,
    });
    const factory = vi
      .spyOn(completion, "createCompletionApi")
      .mockReturnValue(chat);
    const expires = new Date(Date.now() + 60000).toISOString();
    const connection = {
      group_id: group.id,
      mode: "install",
      status: "awaiting_bot",
      action: "await_bot",
      candidate: null,
      attempt_expires_at: expires,
      verified_at: null,
      registration_complete: false,
      access_scope: "registration",
    } as const;
    const issued = {
      connection,
      expires_at: expires,
      launch_url:
        "https://t.me/StudyBot?startgroup=" +
        "x".repeat(43) +
        "&admin=manage_chat",
    };
    let finish!: () => void;
    const issue = vi.spyOn(chat, "issue").mockImplementation(
      () =>
        new Promise((resolve) => {
          finish = () => resolve(issued);
        }),
    );
    vi.spyOn(chat, "read").mockResolvedValue(connection);
    const openLink = vi.fn();
    const c = createRegistrationController(api, publish, {
      client,
      academic,
      clientLaunch: true,
      openLink,
    });
    try {
      await c.authenticate("signed");
      account.save.mockImplementationOnce(
        async (_scope, _op, _input, committed) => {
          committed(stored);
          throw new ApiFailure("network");
        },
      );
      await c.saveAccount({
        login: "demo",
        password: "synthetic",
        consents: [],
      });
      expect(account.save).toHaveBeenCalledOnce();
      expect(publish.mock.lastCall?.[0]).toMatchObject({
        kind: "completion",
        state: { kind: "install" },
      });
      if (scenario === "ready") {
        finish();
        await Promise.resolve();
      }
      const opening = c.connectionIntent("open");
      if (scenario === "ready") await c.connectionIntent("open");
      if (scenario === "suspend") c.suspend();
      if (scenario === "timeout") {
        await vi.advanceTimersByTimeAsync(8000);
        expect(publish.mock.lastCall?.[0]).toMatchObject({
          state: { kind: "install", openError: true },
        });
      }
      if (scenario === "wrong-session") {
        api.state.mockResolvedValueOnce({ ...after, user_id: group.id });
        await c.resume();
        expect(publish.mock.lastCall?.[0].kind).toBe("auth-error");
      }
      if (scenario === "expired")
        issued.expires_at = new Date(Date.now() - 1000).toISOString();
      finish();
      await opening;
      expect(issue).toHaveBeenCalledOnce();
      expect(openLink).toHaveBeenCalledTimes(scenario === "ready" ? 1 : 0);
    } finally {
      c.dispose();
      factory.mockRestore();
    }
  },
);

it("does not accept another client's revision after a refused PUT", async () => {
  const { initial, api, academic, publish, account, transport } = setup();
  const before = universityState(initial);
  api.authenticate.mockResolvedValue(before);
  api.state
    .mockResolvedValueOnce(before)
    .mockResolvedValue({ ...before, next_step: "bot_connection" });
  account.state.mockResolvedValueOnce(absent).mockResolvedValue(stored);
  account.save.mockRejectedValueOnce(
    new ApiFailure("http", 409, {
      code: "university_account_revision_conflict",
      message: "test",
      request_id: "test",
    }),
  );
  const c = createRegistrationController(api, publish, {
    client: createApiClient(
      new URL("https://studgroup.test/api/"),
      transport,
      () => true,
    ),
    academic,
    clientLaunch: true,
  });
  await c.authenticate("synthetic");
  await c.saveAccount({ login: "draft", password: "synthetic", consents: [] });
  expect(publish.mock.lastCall?.[0]).toMatchObject({
    kind: "account",
    account: stored,
    issue: { action: "edit" },
  });
  expect(c.loginDraft()).toBe("draft");
  expect(account.recover).not.toHaveBeenCalled();
  expect(transport).not.toHaveBeenCalled();
  c.dispose();
});

it.each(["credentials_rejected", "captcha_expired", "source_unavailable"])(
  "checks worker rejection on idle step four without inventing credential errors (%s)",
  async (reason) => {
    const { initial, api, academic, publish, account, transport } = setup();
    const next = { ...universityState(initial), next_step: "bot_connection" };
    api.authenticate.mockResolvedValue(next);
    api.state.mockResolvedValue(next);
    account.state.mockResolvedValue(stored);
    transport
      .mockResolvedValueOnce(
        Response.json({
          group_id: group.id,
          mode: "install",
          status: "not_started",
          action: "install",
          candidate: null,
          attempt_expires_at: null,
          verified_at: null,
          registration_complete: false,
          access_scope: "registration",
        }),
      )
      .mockResolvedValueOnce(
        Response.json({
          shared: {
            status: "succeeded",
            stage: "done",
            attempts: 1,
            error_code: null,
          },
          personal: {
            status: "failed",
            stage: "done",
            attempts: 1,
            error_code: reason,
          },
          registration_complete: false,
          access_scope: "registration",
          can_complete: false,
          blockers: [
            "university_verification_required",
            "personal_data_pending",
          ],
        }),
      );
    const c = createRegistrationController(api, publish, {
      client: createApiClient(
        new URL("https://studgroup.test/api/"),
        transport,
        () => true,
      ),
      academic,
      clientLaunch: true,
    });
    await c.authenticate("synthetic");
    await c.poll();
    expect(transport).toHaveBeenCalledTimes(2);
    expect(publish.mock.lastCall?.[0]).toMatchObject(
      reason === "credentials_rejected"
        ? { kind: "account", issue: { field: "credentials", action: "edit" } }
        : { kind: "completion", state: { kind: "install" } },
    );
    expect(account.save).not.toHaveBeenCalled();
    c.dispose();
  },
);
