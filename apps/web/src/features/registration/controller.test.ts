import { afterEach, expect, it, vi } from "vitest";
import { ApiFailure } from "../../shared/api/client";
import type { RegistrationState } from "./api";
import {
  createRegistrationController,
  type RegistrationView,
} from "./controller";

const state = (): RegistrationState => ({
  user_id: "00000000-0000-4000-8000-000000000001",
  registration_session_id: "00000000-0000-4000-8000-000000000002",
  display_name: null,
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
