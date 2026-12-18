import { expect, it } from "vitest";
import { preparationPercent } from "./progress";

it("keeps queued sources stationary and reserves 100 for readiness", () => {
  const p = preparationPercent;
  expect(p(["running", "pending", "pending", "pending"], false)).toBe(5);
  expect(p(["done", "pending", "pending", "pending"], false)).toBe(25);
  expect(p(["done", "reused", "running", "pending"], false)).toBe(55);
  expect(p(["done", "done", "done", "done"], false)).toBe(95);
  expect(p(["done", "done", "done", "done"], true)).toBe(100);
});
