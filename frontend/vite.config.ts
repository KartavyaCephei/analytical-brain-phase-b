/// <reference types="vitest/config" />
import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

export default defineConfig(({ mode }) => ({
  plugins: [react(), tailwindcss()],
  // Small files stay files: the page may load nothing from "data:" but pictures (BLD-9).
  build: { assetsInlineLimit: 0 },
  // public/ holds only the worker of the mock server.
  publicDir: mode === "mocks" || mode === "development" ? "public" : false,
  server: {
    port: 5173,
    strictPort: true,
    // The screens call /api/...; in development that is the FastAPI backend on :8000.
    // (`npm run dev:mocks` answers /api with MSW instead; no backend needed.)
    proxy: {
      "/api": {
        target: "http://localhost:8000",
        changeOrigin: true,
        rewrite: (path) => path.replace(/^\/api/, ""),
      },
    },
  },
  test: {
    environment: "jsdom",
    setupFiles: ["./src/test/setup.ts"],
    include: ["src/**/*.test.{ts,tsx}"],
    css: false,
  },
}));
