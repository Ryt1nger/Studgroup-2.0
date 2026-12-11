import { useEffect, useRef } from "react";
import { createLivingMatterRenderer } from "./livingMatter";
import "./livingMatter.css";

export function LivingMatter() {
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
      draw(time, w);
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
    const observer = new ResizeObserver(() => {
      if (!document.hidden) render();
    });
    observer.observe(c);
    document.addEventListener("visibilitychange", sync);
    reduced.addEventListener("change", sync);
    sync();
    return () => {
      stop();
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
