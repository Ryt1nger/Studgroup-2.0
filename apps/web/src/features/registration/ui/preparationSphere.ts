const count = 5600,
  tau = 2 * Math.PI,
  cycle = 3.8;
const { sin, cos } = Math;
const clamp = (x: number) => Math.max(0, Math.min(1, x));
function ease(x: number) {
  x = clamp(x);
  return x * x * x * (x * (x * 6 - 15) + 10);
}
function random(seed: number) {
  return () => {
    seed = (1664525 * seed + 1013904223) >>> 0;
    return seed / 4294967296;
  };
}

export function preparationParticles() {
  const rand = random(814327);
  return Array.from({ length: count }, (_, i) => {
    const r = Math.cbrt(rand()),
      v = rand() * 2 - 1,
      a = rand() * tau,
      f = r * Math.sqrt(1 - v * v);
    return {
      x: f * cos(a),
      y: r * v,
      z: f * sin(a),
      size: 0.48 + rand() ** 2 * 0.84,
      tone: rand(),
      phase: rand() * tau,
      delay: rand() * 0.1,
      stream: i < count * 0.16 ? i % 5 : -1,
      offset: (rand() - 0.5) * 0.24,
      drift: (rand() - 0.5) * 0.24,
      angle: 0,
      target: null as { x: number; y: number } | null,
    };
  });
}
type Particle = ReturnType<typeof preparationParticles>[number];

// These terms are shared by every particle at the same instant.
function projection(t: number) {
  return {
    t,
    twist: 0.98 + 0.35 * sin(t * 0.57 + 1),
    pitch: 0.75 * sin(t * 0.66 + 1.3),
    pitchScale: 1.1 * sin(t * 0.68 + 0.4),
    roll: 0.52 * sin(t * 0.62),
    rollScale: 0.93 * cos(t * 0.56),
    radius: 147 * (1 + 0.024 * sin(t * 1.15)),
  };
}

// Soft currents affect only a fraction of the volume. Reuse the projection buffer.
function project(
  p: Particle,
  frame: ReturnType<typeof projection>,
  out: { x: number; y: number; r: number; alpha: number },
) {
  const { t } = frame;
  let { x, y, z } = p;
  const k = p.stream;
  if (k >= 0) {
    const u = p.phase + t * (0.62 + k * 0.065) + p.offset;
    const radius = 0.56 + 0.2 * sin(u * 1.35 + k) + p.drift;
    const sx = radius * cos(u),
      sy = 0.58 * sin(u + k * 0.45) + p.offset,
      sz = radius * sin(u) + 0.14 * sin(u * 2.7 + t * 0.51 + k);
    const tilt = k * 1.22 + t * 0.12,
      b = 0.68 + 0.12 * sin(t * 0.63 + k);
    x += (sx - x) * b;
    y += (sy * cos(tilt) - sz * sin(tilt) - y) * b;
    z += (sy * sin(tilt) + sz * cos(tilt) - z) * b;
  }
  let a = t * 0.66 + frame.twist * y + sin(y * 2.8 + t * 1.05) * 0.64;
  let u = x * cos(a) - z * sin(a);
  z = x * sin(a) + z * cos(a);
  x = u;
  a = frame.pitch + x * frame.pitchScale;
  u = y * cos(a) - z * sin(a);
  z = y * sin(a) + z * cos(a);
  y = u;
  a = frame.roll + z * frame.rollScale;
  u = x * cos(a) - y * sin(a);
  y = x * sin(a) + y * cos(a);
  x = u;
  const warp =
    1 +
    0.045 * sin(y * 5 + z * 3 + t * 1.7) +
    0.025 * cos(x * 7 - y * 4 + t * 0.9) +
    0.018 * sin(p.phase + t * 1.2);
  const R = frame.radius * warp;
  const X = (x + 0.035 * sin(y * 5 + z * 4 + t * 1.9)) * R,
    Y = (y + 0.035 * cos(z * 5 - x * 4 - t * 1.5)) * R,
    Z = (z + 0.03 * sin(x * 5 + y * 4 + t * 1.2)) * R;
  const perspective = 1 / (1 - Z / 790),
    depth = clamp((Z + 160) / 320),
    current = 0.5 + 0.5 * sin(X * 0.027 + Y * 0.019 + Z * 0.035 - t * 1.9);
  out.x = X * perspective;
  out.y = Y * perspective;
  out.r = p.size * (0.84 + 0.32 * depth + 0.1 * current) * perspective;
  out.alpha = clamp(
    0.36 + 0.51 * depth ** 0.9 + p.tone * 0.09 + 0.06 * current,
  );
}

function glyph(value: number) {
  const mask = document.createElement("canvas");
  mask.width = 320;
  mask.height = 128;
  const c = mask.getContext("2d", { willReadFrequently: true });
  if (!c) return [];
  c.font = "700 " + (value === 100 ? 94 : 119) + "px Onest, Arial, sans-serif";
  c.textAlign = "center";
  const text = value + "%",
    metrics = c.measureText(text);
  c.fillText(
    text,
    160,
    64 +
      (metrics.actualBoundingBoxAscent - metrics.actualBoundingBoxDescent) / 2,
  );
  const data = c.getImageData(0, 0, 320, 128).data;
  let area = 0;
  for (let i = 3; i < data.length; i += 4) if (data[i]! > 180) area++;
  if (!area) return [];
  const step = Math.sqrt(area / (value < 10 ? 570 : 780)),
    rand = random(900 + value);
  const targets = [];
  for (let j = step / 2; j < 128; j += step)
    for (let i = step / 2; i < 320; i += step) {
      const x = i + (rand() - 0.5) * step * 0.56,
        y = j + (rand() - 0.5) * step * 0.56;
      if (data[4 * (Math.floor(y) * 320 + Math.floor(x)) + 3]! > 180)
        targets.push({
          x: x - 160,
          y: y - 64,
          angle: Math.atan2(y - 64, x - 160),
        });
    }
  return targets.sort((a, b) => a.angle - b.angle);
}

// Sample once per reveal, even if polling updates several tasks during a morph.
export function preparationClock() {
  let lastCycle = -1,
    shown: number | undefined;
  return (t: number, percent: number, still = false) => {
    const index = Math.floor(t / cycle),
      phase = t - index * cycle;
    if (percent === 0) {
      lastCycle = -1;
      shown = undefined;
      return { shown, phase: 0 };
    }
    if (still || percent === 100) {
      lastCycle = -1;
      shown = percent;
      return { shown, phase: 2.2 };
    }
    if (lastCycle !== index) {
      shown = undefined;
      if (phase >= 1.05) {
        shown = percent;
        lastCycle = index;
      }
    }
    return { shown, phase };
  };
}

export function createPreparationRenderer(ctx: CanvasRenderingContext2D) {
  const dots = preparationParticles(),
    clock = preparationClock();
  const f = { x: 0, y: 0, r: 0, alpha: 0 };
  const masks = new Map<number, ReturnType<typeof glyph>>();
  const selected: Particle[] = [];
  const buckets = Array.from({ length: 24 }, () => new Float32Array(count * 3));
  const lengths = new Uint16Array(buckets.length);
  let cached: number | undefined;
  let previousLimit = 0;
  let staticWidth = 0;
  return (
    t: number,
    w: number,
    percent = 0,
    still = false,
    limit = count,
    force = false,
  ) => {
    const { shown, phase } = clock(t, percent, still);
    const settled = phase >= 1.96 && phase <= 2.65;
    // The hold is completely static. It needs one paint, including at 100%.
    if (
      shown !== undefined &&
      !force &&
      settled &&
      staticWidth === w &&
      cached === shown &&
      previousLimit === limit
    )
      return;
    staticWidth = settled ? w : 0;
    if (shown !== undefined && (cached !== shown || previousLimit !== limit)) {
      previousLimit = limit;
      cached = shown;
      const targets = masks.get(shown) ?? glyph(shown);
      masks.set(shown, targets);
      const reveal = projection(t + 0.4);
      // Stratified sampling keeps the five currents and the bulk represented.
      for (const p of selected) p.target = null;
      selected.length = 0;
      for (let i = 0; i < targets.length; i++) {
        const index = Math.floor(((i + 0.5) * limit) / targets.length);
        const p = dots[Math.floor((index * count) / limit)]!;
        project(p, reveal, f);
        p.angle = Math.atan2(f.y, f.x);
        selected.push(p);
      }
      selected
        .sort((a, b) => a.angle - b.angle)
        .forEach((p, i) => {
          p.target = targets[i]!;
        });
    }
    ctx.clearRect(0, 0, w, w);
    ctx.save();
    ctx.translate(w / 2, w * 0.46);
    ctx.scale(w / 400, w / 400);
    ctx.fillStyle = "#08090a";
    const frame = projection(t);
    const density = Math.min(1.48, Math.sqrt(count / limit));
    lengths.fill(0);
    for (let i = 0; i < limit; i++) {
      const p = dots[Math.floor((i * count) / limit)]!;
      const m =
        shown === undefined
          ? 0
          : ease((phase - 1.05 - p.delay) / 0.8) *
            (1 - ease((phase - 2.65 - p.delay) / 0.88));
      if (m === 1 && !p.target) continue;
      if (m < 1) project(p, frame, f);
      let { x, y, r, alpha } = f;
      r *= density;
      if (m > 0) {
        const arc = sin(Math.PI * m);
        if (p.target) {
          const angle = arc * (0.38 + 0.25 * sin(p.phase));
          x =
            (f.x * cos(angle) - f.y * sin(angle)) * (1 - m) +
            p.target.x * m +
            arc * 10 * sin(p.phase + t);
          y =
            (f.x * sin(angle) + f.y * cos(angle)) * (1 - m) +
            p.target.y * m +
            arc * 10 * cos(p.phase + t);
          r += (0.95 + 0.12 * p.tone - r) * m;
          alpha += (0.92 + 0.08 * p.tone - alpha) * m;
        } else {
          const spread = 1 + 0.17 * m + 0.11 * arc;
          x *= spread;
          y *= spread;
          r *= 1 - 0.37 * m;
          alpha *= (1 - m) ** 2.7;
        }
      }
      if (alpha < 0.008) continue;
      // All dots have the same ink. Batch circles of similar opacity into
      // disjoint subpaths instead of submitting thousands of canvas fills.
      const bucket = Math.max(0, Math.round(alpha * buckets.length) - 1);
      const buffer = buckets[bucket]!;
      const end = lengths[bucket]!;
      buffer[end] = x;
      buffer[end + 1] = y;
      buffer[end + 2] = r;
      lengths[bucket] = end + 3;
    }
    for (let i = 0; i < buckets.length; i++) {
      const end = lengths[i]!;
      if (!end) continue;
      const buffer = buckets[i]!;
      ctx.globalAlpha = (i + 1) / buckets.length;
      ctx.beginPath();
      for (let j = 0; j < end; j += 3) {
        const x = buffer[j]!,
          y = buffer[j + 1]!,
          r = buffer[j + 2]!;
        ctx.moveTo(x + r, y);
        ctx.arc(x, y, r, 0, tau);
      }
      ctx.fill();
    }
    ctx.restore();
  };
}
