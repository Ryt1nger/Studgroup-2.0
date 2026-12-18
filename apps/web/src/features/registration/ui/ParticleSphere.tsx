import { useEffect, useRef } from "react";
import { createLivingMatterRenderer } from "./livingMatter";
import "./livingMatter.css";

export function LivingMatter({ percent }: { percent?: number }) {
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
    const draw = createLivingMatterRenderer(ctx);
    const reduced = window.matchMedia("(prefers-reduced-motion: reduce)");
    let frameId = 0;
    let time = 2;
    let last = 0;
    let lastDraw = 0;
    let shown = target.current;
    let lastStep = time;
    const render = () => {
      const w = c.clientWidth;
      if (!w) return;
      const d = Math.min(window.devicePixelRatio || 1, 2);
      const pixels = Math.round(w * d);
      if (c.width !== pixels || c.height !== pixels) {
        c.width = pixels;
        c.height = pixels;
      }
      ctx.setTransform(d, 0, 0, d, 0, 0);
      const goal = target.current;
      if (goal === undefined || shown === undefined || reduced.matches) {
        shown = goal;
      } else if (goal < shown) {
        shown = goal;
      } else if (goal > shown && time - lastStep >= 0.54) {
        shown = Math.min(goal, shown + 5);
        lastStep = time;
      }
      draw(time, w, shown, reduced.matches);
      if (shown !== undefined && c.dataset.percent !== String(shown)) {
        c.dataset.percent = String(shown);
      }
    };
    const stop = () => {
      cancelAnimationFrame(frameId);
      frameId = 0;
    };
    const frame = (now: number) => {
      frameId = 0;
      if (document.hidden || reduced.matches) return;
      time += Math.min(0.05, (now - last) / 1000);
      last = now;
      if (now - lastDraw > 26) {
        render();
        lastDraw = now;
      }
      frameId = requestAnimationFrame(frame);
    };
    const sync = () => {
      stop();
      if (document.hidden) return;
      render();
      if (!reduced.matches) {
        last = performance.now();
        lastDraw = last;
        frameId = requestAnimationFrame(frame);
      }
    };
    redraw.current = () => {
      if (!document.hidden) render();
    };
    const observer = new ResizeObserver(() => {
      if (!document.hidden) render();
    });
    observer.observe(c);
    document.addEventListener("visibilitychange", sync);
    reduced.addEventListener("change", sync);
    sync();
    return () => {
      stop();
      redraw.current = () => {};
      observer.disconnect();
      document.removeEventListener("visibilitychange", sync);
      reduced.removeEventListener("change", sync);
    };
  }, []);
  return (
    <div className="living-matter">
      <canvas ref={canvas} aria-hidden="true" />
    </div>
  );
}
