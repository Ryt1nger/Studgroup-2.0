import { afterEach, expect, it, vi } from "vitest";
import { ApiFailure } from "../../shared/api/client";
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
  const academic = {
    institutions: vi
      .fn()
      .mockResolvedValue({ institutions: [{ id: "ranepa", name: "РАНХиГС" }] }),
    save: vi.fn(),
    restore: vi.fn(),
    invalidate: vi.fn(),
  };
  const account = {
    state: vi.fn().mockResolvedValue(absent),
    documents: vi.fn().mockResolvedValue(documents),
    begin: vi
      .fn()
      .mockReturnValue({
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
  return {
    initial,
    api,
    publish,
    academic,
    account,
    controller: createRegistrationController(api, publish, {
      academic,
      account,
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
      groupCode: group.group_code,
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
  academic.save.mockResolvedValue(universityState(initial));
  await controller.saveGroup(" DEMO-01.2 ");
  expect(academic.save).toHaveBeenCalledWith(
    expect.objectContaining({ state: first }),
    { institution_id: "ranepa", group_code: " DEMO-01.2 " },
  );
  expect(publish).toHaveBeenLastCalledWith(
    expect.objectContaining({ kind: "account", documents }),
  );
  controller.dispose();
});

it("closed catalog never exposes a hardcoded selection", async () => {
  const { initial, api, academic, publish, controller } = setup();
  api.authenticate.mockResolvedValue(academicState(initial));
  api.state.mockResolvedValue(academicState(initial));
  academic.institutions.mockResolvedValue({ institutions: [] });
  await controller.authenticate("synthetic");
  expect(publish).toHaveBeenLastCalledWith(
    expect.objectContaining({ kind: "auth-error", retryable: true }),
  );
  await controller.saveGroup("DEMO-01.2");
  expect(academic.save).not.toHaveBeenCalled();
  controller.dispose();
});

it("requires independent document acceptance and canonical next step after LK storage", async () => {
  const { initial, api, account, publish, controller } = setup();
  const first = universityState(initial);
  const next = {
    ...first,
    next_step: "bot_connection",
  } satisfies RegistrationState;
  api.authenticate.mockResolvedValue(first);
  api.state.mockResolvedValue(first);
  await controller.authenticate("synthetic");
  await controller.saveAccount({
    login: "synthetic-login",
    password: "synthetic-secret",
    dataProcessing: true,
    accountAccess: false,
  });
  expect(account.save).not.toHaveBeenCalled();
  api.state.mockResolvedValue(next);
  account.recover.mockResolvedValue({
    account: stored,
    registration: next,
    revisionChanged: true,
  });
  await controller.saveAccount({
    login: "synthetic-login",
    password: "synthetic-secret",
    dataProcessing: true,
    accountAccess: true,
  });
  expect(account.save).toHaveBeenCalledTimes(1);
  expect(account.recover).toHaveBeenCalledTimes(1);
  expect(publish).toHaveBeenLastCalledWith({
    kind: "connection-pending",
    groupCode: group.group_code,
    account: stored,
  });
  expect(
    publish.mock.calls.some(([view]) =>
      JSON.stringify(view).includes("synthetic-secret"),
    ),
  ).toBe(false);
  controller.dispose();
});

it("ambiguous LK write re-reads state without replay and requires a new explicit action", async () => {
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
    dataProcessing: true,
    accountAccess: true,
  });
  expect(account.save).toHaveBeenCalledTimes(1);
  expect(account.recover).toHaveBeenCalledTimes(1);
  expect(publish).toHaveBeenLastCalledWith(
    expect.objectContaining({
      kind: "account",
      error: true,
      submitting: false,
    }),
  );
  await controller.resume();
  expect(account.save).toHaveBeenCalledTimes(1);
  controller.dispose();
});
