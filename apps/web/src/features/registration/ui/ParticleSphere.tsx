import { createPreparationRenderer } from "./preparationSphere";
import { useEffect, useRef } from "react";
import { createLivingMatterRenderer } from "./livingMatter";
import "./livingMatter.css";

export function LivingMatter({ percent }: { percent?: number }) {
  const preparation = percent !== undefined;
  const target = useRef(percent);
  const redraw = useRef<() => void>(() => {});
  useEffect(() => {
    target.current = percent;
    redraw.current();
  }, [percent]);
  const canvas = useRef<HTMLCanvasElement>(null);
  useEffect(() => {
    const c = canvas.current;
    const ctx = c?.getContext("2d");
    if (!c || !ctx) return;
    const draw = preparation
      ? createPreparationRenderer(ctx)
      : createLivingMatterRenderer(ctx);
    const reduced = window.matchMedia("(prefers-reduced-motion: reduce)");
    let frameId = 0;
    let time = preparation ? 0 : 2;
    let last = 0;
    let width = c.clientWidth;
    let limit = navigator.hardwareConcurrency <= 4 ? 2800 : 5600;
    let slow = 0;
    let repaint = true;
    const schedule = () => {
      if (!document.hidden && !frameId) frameId = requestAnimationFrame(frame);
    };
    const frame = (now: number) => {
      frameId = 0;
      if (document.hidden || !width) return;
      const shown = target.current;
      const still = reduced.matches || shown === 100;
      const elapsed = last ? Math.max(0, now - last) : 0;
      last = now;
      if (!still) time += Math.min(50, elapsed) / 1000;
      const start = performance.now();
      const d = Math.min(window.devicePixelRatio || 1, 2);
      const pixels = Math.round(width * d);
      if (c.width !== pixels || c.height !== pixels) {
        repaint = true;
        c.width = pixels;
        c.height = pixels;
      }
      ctx.setTransform(d, 0, 0, d, 0, 0);
      draw(time, width, shown, reduced.matches, limit, repaint);
      repaint = false;
      if (shown !== undefined && c.dataset.percent !== String(shown))
        c.dataset.percent = String(shown);
      if (still) return;
      // Downgrade only on sustained misses. Keep a stable particle subset
      // throughout each reveal, with all digit targets at every quality.
      slow =
        elapsed > 24 || performance.now() - start > 10
          ? slow + 1
          : Math.max(0, slow - 1);
      if (slow >= 5 && limit > 2800 && (!preparation || time % 3.8 < 1)) {
        limit = 2800;
        slow = 0;
      }
      schedule();
    };
    const sync = () => {
      cancelAnimationFrame(frameId);
      repaint = true;
      frameId = last = 0;
      schedule();
    };
    redraw.current = schedule;
    const observer = new ResizeObserver(([entry]) => {
      if (entry && width !== entry.contentRect.width) {
        width = entry.contentRect.width;
        schedule();
      }
    });
    observer.observe(c);
    c.addEventListener("contextrestored", sync);
    document.addEventListener("visibilitychange", sync);
    reduced.addEventListener("change", sync);
    schedule();
    return () => {
      cancelAnimationFrame(frameId);
      redraw.current = () => {};
      observer.disconnect();
      c.removeEventListener("contextrestored", sync);
      document.removeEventListener("visibilitychange", sync);
      reduced.removeEventListener("change", sync);
    };
  }, [preparation]);
  return (
    <div className="living-matter">
      <canvas ref={canvas} aria-hidden="true" />
    </div>
  );
}
