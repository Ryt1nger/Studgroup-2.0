import { expect, it } from "vitest";
import { createParticles, PARTICLE_COUNT } from "./livingMatter";

it("reproduces the approved seed and dense spherical distribution", () => {
  const particles = createParticles();
  expect(particles).toHaveLength(3600);
  expect(PARTICLE_COUNT).toBe(3600);
  expect(particles).toEqual(createParticles());
  const octants = new Set<string>();
  for (const p of particles) {
    const radius = Math.hypot(p.x, p.y, p.z);
    expect(radius).toBeGreaterThanOrEqual(0.54);
    expect(radius).toBeLessThanOrEqual(1);
    octants.add([p.x > 0, p.y > 0, p.z > 0].join(","));
  }
  expect(octants.size).toBe(8);
});
