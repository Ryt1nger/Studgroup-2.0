// Port of the approved Living Matter HTML prototype, seed 7219.
// Geometry and motion equations are kept; frame objects are reused.
export const PARTICLE_COUNT = 3600;

interface Particle {
  x: number;
  y: number;
  z: number;
  p: number;
  s: number;
  f: number;
}

export function createParticles(): Particle[] {
  let seed = 7219;
  const rand = () => {
    seed = (1664525 * seed + 1013904223) >>> 0;
    return seed / 4294967296;
  };
  return Array.from({ length: PARTICLE_COUNT }, () => {
    const y = rand() * 2 - 1;
    const a = rand() * Math.PI * 2;
    const r = Math.sqrt(1 - y * y);
    const rad = 0.54 + 0.46 * Math.pow(rand(), 0.25);
    return {
      x: r * Math.cos(a) * rad,
      y: y * rad,
      z: r * Math.sin(a) * rad,
      p: rand() * 6.283,
      s: 0.4 + rand() * 1.5,
      f: 0.65 + rand() * 1.6,
    };
  });
}

export function createLivingMatterRenderer(ctx: CanvasRenderingContext2D) {
  const particles = createParticles();
  const clusters = Array.from({ length: 9 }, () => ({ x: 0, y: 0, z: 0 }));
  const dots = particles.map(() => ({
    x: 0,
    y: 0,
    radius: 0,
    opacity: 0,
  }));
  return (
    t: number,
    w: number,
    _percent?: number,
    _still?: boolean,
    limit = PARTICLE_COUNT,
  ) => {
    const length = Math.min(limit, PARTICLE_COUNT);
    const density = Math.sqrt(PARTICLE_COUNT / length);
    const R = w * 0.398;
    const scale = w / 400;
    const angle = t * 0.24;
    const ca = Math.cos(angle);
    const sa = Math.sin(angle);
    clusters.forEach((a, i) => {
      a.x = 0.68 * Math.sin(t * (0.4 + i * 0.045) + i * 2.7);
      a.y = 0.65 * Math.cos(t * (0.3 + i * 0.038) + i * 1.9);
      a.z = 0.67 * Math.sin(t * 0.43 + i * 3.1);
    });
    for (let i = 0; i < length; i++) {
      const p = particles[i]!;
      const u =
        Math.sin(p.y * 4.5 + p.z * 3.6 + t * 1.35) +
        0.5 * Math.sin(p.x * 7 - p.z * 5 - t * 0.9);
      const v =
        Math.cos(p.z * 4.2 + p.x * 3.2 - t * 1.15) +
        0.5 * Math.cos(p.y * 6 + p.x * 5 + t * 1.2);
      const q =
        Math.sin(p.x * 4.8 + p.y * 4 - t * 0.95) +
        0.5 * Math.sin(p.z * 7 - p.y * 4 + t * 0.9);
      const breathing = 1 + 0.025 * Math.sin(t * 1.25 + p.p);
      const X = p.x * breathing + 0.061 * u + 0.023 * Math.sin(p.p + t * p.f);
      const Y =
        p.y * breathing + 0.061 * v + 0.023 * Math.cos(p.p + t * p.f * 0.7);
      const Z = p.z * breathing + 0.061 * q;
      let energy = 0;
      for (const a of clusters) {
        const dist = (X - a.x) ** 2 + (Y - a.y) ** 2 + (Z - a.z) ** 2;
        energy += Math.exp(-dist * 5.2);
      }
      const turbulence =
        0.5 +
        0.5 *
          Math.sin(X * 9 + Y * 7 + Math.sin(Z * 9 + t * 1.3) * 3 + t * 1.45);
      energy = Math.min(
        1,
        0.16 + energy * 0.48 + turbulence * turbulence * 0.48,
      );
      const x = X * ca + Z * sa;
      const z = Z * ca - X * sa;
      const y = Y * 0.97 - z * 0.243;
      const depth = Y * 0.243 + z * 0.97;
      const persp = 2.8 / (2.8 - depth * 0.48);
      const flicker = 0.8 + 0.2 * Math.sin(t * p.f + p.p + u);
      const dot = dots[i];
      if (!dot) return;
      dot.x = w / 2 + x * R * persp;
      dot.y = w / 2 + y * R * persp;
      dot.radius =
        (0.32 + p.s * 0.21 + Math.pow(energy, 2) * 2.1) * persp * scale;
      dot.opacity = Math.min(
        0.99,
        (0.16 + Math.pow(energy, 1.3) * 0.84) *
          (0.48 + (0.52 * (depth + 1)) / 2) *
          flicker,
      );
    }
    // Black alpha over black is order independent.
    ctx.clearRect(0, 0, w, w);
    ctx.fillStyle = "#000";
    for (let i = 0; i < length; i++) {
      const dot = dots[i]!;
      ctx.globalAlpha = dot.opacity;
      ctx.beginPath();
      ctx.arc(
        dot.x,
        dot.y,
        Math.max(0.2, dot.radius * density),
        0,
        Math.PI * 2,
      );
      ctx.fill();
    }
    ctx.globalAlpha = 1;
  };
}
