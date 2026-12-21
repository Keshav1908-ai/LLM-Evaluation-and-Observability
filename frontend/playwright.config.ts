import { defineConfig, devices } from "@playwright/test";

/**
 * End-to-end tests run against a real backend + frontend.
 *
 * Locally: start both servers yourself (see README) and run `npm run e2e`, or set E2E_START_SERVERS=1 to let
 * Playwright start them (backend on SQLite, seeded demo data). CI starts them in the workflow.
 */
const BASE_URL = process.env.E2E_BASE_URL ?? "http://127.0.0.1:3000";
const PY = process.env.E2E_PYTHON ?? (process.platform === "win32" ? ".venv/Scripts/python" : ".venv/bin/python");

export default defineConfig({
  testDir: "./e2e",
  timeout: 60_000,
  expect: { timeout: 15_000 },
  fullyParallel: false,
  workers: 1,
  retries: process.env.CI ? 1 : 0,
  reporter: process.env.CI ? [["list"], ["html", { open: "never" }]] : "list",
  use: {
    baseURL: BASE_URL,
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
  },
  projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"], viewport: { width: 1440, height: 900 } } }],
  webServer: process.env.E2E_START_SERVERS
    ? [
        {
          command: `${PY} -m uvicorn app.main:app --host 127.0.0.1 --port 8000`,
          cwd: "../backend",
          url: "http://127.0.0.1:8000/health",
          reuseExistingServer: true,
          timeout: 120_000,
        },
        { command: "npm run start", url: BASE_URL, reuseExistingServer: true, timeout: 180_000 },
      ]
    : undefined,
});
