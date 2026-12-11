import { readFileSync } from "node:fs";
import { defineConfig, loadEnv } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), "");
  const target = new URL(
    process.env.SG_API_PROXY_TARGET ||
      env.SG_API_PROXY_TARGET ||
      "http://127.0.0.1:8000",
  );
  if (
    target.protocol !== "http:" ||
    !["127.0.0.1", "localhost", "[::1]"].includes(target.hostname) ||
    target.username ||
    target.password ||
    target.pathname !== "/" ||
    target.search ||
    target.hash
  ) {
    throw new Error("Vite API proxy requires a local HTTP origin");
  }
  const proxy = {
    "/api/": {
      target: target.origin,
      // The isolated TLS terminator supplies the trusted external scheme.
      headers:
        mode === "registration-test"
          ? { "X-Forwarded-Proto": "https" }
          : undefined,
      rewrite: (path: string) => path.replace(/^\/api/, ""),
    },
  };
  const https =
    mode === "registration-test"
      ? {
          key: readFileSync(process.env.SG_TEST_TLS_KEY || ""),
          cert: readFileSync(process.env.SG_TEST_TLS_CERT || ""),
        }
      : undefined;
  return {
    plugins: [react()],
    server: {
      proxy,
      https,
      allowedHosts:
        mode === "registration-test" ? ["registration.test"] : undefined,
    },
    preview: { proxy },
  };
});
