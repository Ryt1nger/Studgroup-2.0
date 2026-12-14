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
