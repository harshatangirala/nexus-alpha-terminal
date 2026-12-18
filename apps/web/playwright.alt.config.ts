// Same as playwright.config.ts on port 8741, for running e2e while the live terminal occupies 8730:
//   npx playwright test -c playwright.alt.config.ts
import { defineConfig } from "@playwright/test";

// Uses the locally installed Microsoft Edge (no browser download). The backend serves the
// production build from apps/web/dist; e2e runs on a throwaway data dir so state is clean
// (scripts/test.ps1 deletes data/e2e first).
// The 500-symbol soak test runs on its own, against its own data dir:
//   $env:NEXUS_PERF="1"; npx playwright test      (or scripts\perf.ps1)
const env = (globalThis as { process?: { env: Record<string, string | undefined> } }).process?.env ?? {};  // no @types/node here
const perf = !!env.NEXUS_PERF;

export default defineConfig({
  testDir: "e2e",
  ...(perf ? { testMatch: "**/perf.spec.ts" } : { testIgnore: "**/perf.spec.ts" }),
  timeout: 60_000,
  workers: 1,
  reporter: [["list"]],
  outputDir: "test-results",
  use: {
    baseURL: "http://127.0.0.1:8741",
    channel: "msedge",
    viewport: { width: 1440, height: 900 },
    colorScheme: "dark",
  },
  webServer: {
    command: "uv run python -m nexus.main",
    cwd: "../../services/api",
    url: "http://127.0.0.1:8741/api/v1/health",
    reuseExistingServer: false,
    timeout: 60_000,
    // Real contract calendars/lot sizes from the cached public masters when present (fresh clones fall back).
    env: { NEXUS_MODE: "DEMO", NEXUS_PORT: "8741", NEXUS_DATA_DIR: perf ? "../../data/perf" : "../../data/e2e", NEXUS_CACHE_DIR: "../../data/cache" },
  },
});
