import { defineConfig, devices } from "@playwright/test";

// Expects the API (serving the built client) on :8000 and a worker, started by scripts/start.
export default defineConfig({
  testDir: "e2e",
  timeout: 240_000,
  expect: { timeout: 15_000 },
  workers: 1,
  reporter: [["list"]],
  use: {
    baseURL: process.env.CHRONOS_BASE_URL ?? "http://127.0.0.1:8000",
    trace: "retain-on-failure",
    actionTimeout: 15_000,
    // CHRONOS_GPU=1 uses the graphics card, so the 3D sky is drawn (screenshots, tour, its own check).
    launchOptions: process.env.CHRONOS_GPU
      ? { channel: "chromium", args: ["--use-angle=d3d11", "--ignore-gpu-blocklist"] }
      : {},
  },
  projects: [
    { name: "desktop", testIgnore: /accessibility/, use: { ...devices["Desktop Chrome"] } },
    // Scans run after the journeys, so tables, charts and evidence exist on every page.
    { name: "a11y", testMatch: /accessibility/, use: { ...devices["Desktop Chrome"] } },
    { name: "mobile", use: { ...devices["Pixel 7"] } },
  ],
});
