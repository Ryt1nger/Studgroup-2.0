import { describe, expect, it } from "vitest";
import { decodePreparation, preparationView } from "./preparation";

const job = {
  status: "running",
  stage: "collecting",
  attempts: 1,
  error_code: null,
};
const done = { ...job, status: "succeeded", stage: "done" };
const pending = {
  shared: done,
  personal: job,
  registration_complete: false,
  access_scope: "registration",
  can_complete: false,
  blockers: ["personal_data_pending"],
};
const eligible = {
  ...pending,
  personal: done,
  can_complete: true,
  blockers: [],
};

describe("preparation projection", () => {
  it("uses shared success and the aggregate personal job", () => {
    expect(decodePreparation(pending).rows).toEqual({
      lk: "done",
      "group-schedule": "done",
      "personal-schedule": "running",
      attendance: "running",
      performance: "running",
      admission: "pending",
    });
  });

  it("can complete is not product access", () => {
    expect(preparationView(decodePreparation(eligible))).toMatchObject({
      kind: "preparing",
      canComplete: true,
      rows: { admission: "pending" },
    });
  });

  it("requires historical completion and current product scope", () => {
    expect(
      preparationView(
        decodePreparation({
          ...eligible,
          registration_complete: true,
          access_scope: "product",
        }),
      ),
    ).toEqual({ kind: "ready" });
    expect(
      preparationView(
        decodePreparation({
          ...eligible,
          registration_complete: true,
          can_complete: false,
          blockers: ["telegram_membership_required"],
        }),
      ).kind,
    ).toBe("preparing");
  });

  it("does not grant access on changed or missing evidence", () => {
    const view = decodePreparation({
      ...eligible,
      can_complete: false,
      blockers: [
        "university_verification_required",
        "personal_evidence_changed",
      ],
    });
    expect(view.rows.lk).toBe("pending");
    expect(view.rows.performance).toBe("pending");
    expect(view.admitted).toBe(false);
  });

  it.each([
    { ...pending, can_complete: true },
    { ...pending, registration_complete: true, access_scope: "product" },
    { ...eligible, access_scope: "product" },
    { ...eligible, personal: { ...done, stage: "waiting" } },
    { ...eligible, blockers: [false] },
  ])("rejects inconsistent admission or malformed job", (data) => {
    expect(() => decodePreparation(data)).toThrow();
  });
});

it.each(["queued", "not_started", "retry_wait"])(
  "waits indefinitely for %s sources without granting entry",
  (status) => {
    const waiting = { ...job, status, stage: "waiting", attempts: 0 };
    for (const [shared, personal] of [
      [waiting, waiting],
      [done, waiting],
      [waiting, done],
    ]) {
      const view = preparationView(
        decodePreparation({
          ...pending,
          shared,
          personal,
          blockers: [
            "telegram_membership_required",
            ...(shared === waiting ? ["public_data_pending"] : []),
            ...(personal === waiting ? ["personal_data_pending"] : []),
          ],
        }),
      );
      expect(view).toMatchObject({
        kind: "preparing",
        canComplete: false,
        failed: false,
        telegram: "pending",
        rows: {
          "group-schedule": shared === done ? "done" : "pending",
          "personal-schedule": personal === done ? "done" : "pending",
        },
      });
    }
  },
);

it("distinguishes confirmed credential rejection from source and CAPTCHA outages", () => {
  for (const code of [
    "credentials_rejected",
    "source_rejected",
    "source_unavailable",
    "captcha_unavailable",
  ]) {
    const result = decodePreparation({
      ...pending,
      personal: { ...job, status: "failed", stage: "done", error_code: code },
      blockers: ["university_verification_required", "personal_data_pending"],
    });
    expect(result.credentialsRejected).toBe(code === "credentials_rejected");
  }
});

it("distinguishes a failed CAPTCHA from credentials and infrastructure", () => {
  for (const error_code of [
    "captcha_expired",
    "source_unavailable",
    "credentials_rejected",
  ]) {
    const decoded = decodePreparation({
      ...pending,
      blockers: ["university_verification_required"],
      personal: { ...job, status: "failed", stage: "done", error_code },
    });
    expect(decoded.credentialsRejected).toBe(
      error_code === "credentials_rejected",
    );
    expect(!!decoded.captchaFailed).toBe(error_code === "captcha_expired");
    expect(decoded.canComplete).toBe(false);
  }
});
