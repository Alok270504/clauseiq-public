import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

// The browser gets one script and one stylesheet. scripts/prerender.mjs then writes a finished
// HTML file for every page, so the text is there before any script runs.
export default defineConfig(({ isSsrBuild }) => ({
  plugins: [react(), tailwindcss()],
  build: isSsrBuild
    ? { copyPublicDir: false, emptyOutDir: false }
    : { outDir: "dist", emptyOutDir: false, manifest: true, assetsInlineLimit: 0, rollupOptions: { input: { client: "src/client.tsx" } } },
  test: { include: ["tests/**/*.test.ts"] },
}));
