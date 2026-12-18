import { defineConfig } from "vitest/config";
import react from "@vitejs/plugin-react";

// Dev server proxies the local API (loopback only). Production build is served by FastAPI.
const API = "http://127.0.0.1:8730";

export default defineConfig({
  plugins: [react()],
  server: {
    host: "127.0.0.1",
    port: 5173,
    strictPort: true,
    proxy: {
      "/api": { target: API, changeOrigin: true },
      "/ws": { target: API.replace("http", "ws"), ws: true, changeOrigin: true },
    },
  },
  build: {
    outDir: "dist", sourcemap: false, chunkSizeWarningLimit: 900,
    // two pages: NEXUS (index.html) and Tangirala Terminal (tangirala.html, served at /tt)
    rollupOptions: { input: { main: "index.html", tangirala: "tangirala.html" } },
  },
  test: { include: ["src/**/*.test.ts"], environment: "node" },
});
