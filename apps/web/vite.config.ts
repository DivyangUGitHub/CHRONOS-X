import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

// The dev server proxies /api so the browser always talks to one origin (cookies stay SameSite=Strict).
export default defineConfig({
  plugins: [react()],
  server: { port: 5173, strictPort: true, proxy: { "/api": "http://127.0.0.1:8000" } },
  // Small fonts must stay files: the content security policy refuses data: fonts.
  build: { chunkSizeWarningLimit: 900, assetsInlineLimit: 0 },
  test: { include: ["src/**/*.test.ts"], environment: "node" },
});
