import { afterEach, expect, it, vi } from "vitest";
import { ApiFailure } from "../../shared/api/client";
import { decodeState, type RegistrationState } from "./api";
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

function setup() {
  const initial = state();
  const api = {
    authenticate: vi.fn().mockResolvedValue(initial),
    state: vi.fn().mockResolvedValue(initial),
    save: vi.fn(),
    logout: vi.fn().mockResolvedValue({ status: "ok" }),
  };
  const publish = vi.fn<(view: RegistrationView) => void>();
  return {
    initial,
    api,
    publish,
    controller: createRegistrationController(api, publish),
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
  expect(publish).toHaveBeenLastCalledWith({ kind: "saved" });
  controller.dispose();
});
