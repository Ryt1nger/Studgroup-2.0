import { defineConfig, loadEnv } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig(({ mode }) => {
  if (mode === "registration-test") {
    throw new Error("Use the separate isolated registration test build config");
  }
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
      rewrite: (path: string) => path.replace(/^\/api/, ""),
    },
  };
  return { plugins: [react()], server: { proxy }, preview: { proxy } };
});
