import { Buffer } from "node:buffer";
import { build } from "vite";
import react from "@vitejs/plugin-react";
import { mkdtemp, mkdir, readFile, writeFile, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { dirname, isAbsolute, join, resolve } from "node:path";
import process from "node:process";

const target = process.argv[2];
if (!target || !isAbsolute(target) || !target.endsWith(".html")) {
  throw new Error("Specify an absolute .html output path");
}
const temp = await mkdtemp(join(tmpdir(), "sg-visual-review-"));
try {
  await build({
    configFile: false,
    mode: "visual-review",
    publicDir: false,
    plugins: [react()],
    define: { "process.env.NODE_ENV": JSON.stringify("production") },
    build: {
      outDir: temp,
      emptyOutDir: true,
      cssCodeSplit: false,
      lib: {
        entry: resolve("tests/visual-integration/visual-review.tsx"),
        name: "SGVisualReview",
        formats: ["iife"],
        fileName: () => "visual-review.js",
        cssFileName: "visual-review",
      },
    },
  });
  const js = (await readFile(join(temp, "visual-review.js"), "utf8")).replace(
    /<\/script/gi,
    "<\\/script",
  );
  const css = (await readFile(join(temp, "visual-review.css"), "utf8")).replace(
    /<\/style/gi,
    "<\\/style",
  );
  const html =
    "<!doctype html><html lang=\"ru\"><head><meta charset=\"utf-8\"><meta name=\"viewport\" content=\"width=device-width,initial-scale=1,viewport-fit=cover\"><meta http-equiv=\"Content-Security-Policy\" content=\"default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data:; font-src data:; connect-src 'none'; form-action 'none'; base-uri 'none'; object-src 'none'\"><title>StudGroup V3 — Visual Demo</title><style>" +
    css +
    '</style></head><body><div id="root"></div><script>' +
    js +
    "</script></body></html>";
  await mkdir(dirname(target), { recursive: true });
  await writeFile(target, html);
  process.stdout.write(
    "Autonomous visual demo: " +
      target +
      " (" +
      Buffer.byteLength(html) +
      " bytes)\n",
  );
} finally {
  await rm(temp, { recursive: true, force: true });
}
