import { resolve } from "node:path";
import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// Separate, never-deployed browser fixture build. The production entry is not
// built with this config. The real gateway serves these isolated static assets.
export default defineConfig(({ mode }) => {
  const outDir = process.env.SG_TEST_ASSET_DIR;
  if (mode !== "registration-test" || !outDir || !outDir.startsWith("/")) {
    throw new Error(
      "An isolated registration test output directory is required",
    );
  }
  return {
    plugins: [react()],
    build: {
      outDir,
      emptyOutDir: true,
      rollupOptions: {
        input: resolve("tests/integration/registration-live.html"),
      },
    },
  };
});
