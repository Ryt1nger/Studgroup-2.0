import { expect, it } from "vitest";
import { preparationClock, preparationParticles } from "./preparationSphere";
it("fills the core and keeps five subtle streams", () => {
  const dots = preparationParticles();
  expect(dots.length).toBe(5600);
  expect(dots.filter((p) => p.stream >= 0)).toHaveLength(896);
  expect(new Set(dots.map((p) => p.stream))).toEqual(
    new Set([-1, 0, 1, 2, 3, 4]),
  );
  expect(
    dots.filter((p) => Math.hypot(p.x, p.y, p.z) < 0.5).length,
  ).toBeGreaterThan(600);
});
it("takes the latest value every 3.8s without stepping through missed updates", () => {
  const tick = preparationClock();
  expect(tick(0.9, 10).shown).toBeUndefined();
  expect(tick(1.06, 15).shown).toBe(15);
  expect(tick(2.42, 65).shown).toBe(15);
  expect(tick(3.82, 75).shown).toBeUndefined();
  expect(tick(4.86, 90).shown).toBe(90);
  expect(tick(5, 100)).toEqual({ shown: 100, phase: 2.2 });
  expect(tick(6, 30, true)).toEqual({ shown: 30, phase: 2.2 });
});

it("keeps the sphere visible instead of morphing into a placeholder zero", () => {
  const tick = preparationClock();
  for (const t of [0, 2.2, 6, 9.8]) expect(tick(t, 0).shown).toBeUndefined();
  expect(tick(10, 25).shown).toBe(25);
});
