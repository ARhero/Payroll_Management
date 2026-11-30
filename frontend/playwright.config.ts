import { defineConfig, devices } from '@playwright/test';

/**
 * End-to-end tests. By default Playwright starts its own API (port 8001) against the
 * `payrolls_e2e` database (rebuilt first unless E2E_RESET=0) and a Vite dev server on 5174.
 * Set E2E_BASE_URL to run against an already running app instead (no reset, no servers).
 */
const external = process.env.E2E_BASE_URL;
const databaseUrl =
  process.env.E2E_DATABASE_URL ?? 'postgresql://payrolls@localhost:5432/payrolls_e2e';
const apiPort = process.env.E2E_API_PORT ?? '8001';
const webPort = process.env.E2E_WEB_PORT ?? '5174';
const reset = process.env.E2E_RESET !== '0';

export default defineConfig({
  testDir: './e2e',
  timeout: 5 * 60_000,
  expect: { timeout: 20_000 },
  fullyParallel: false,
  workers: 1,
  retries: 0,
  reporter: [['list'], ['html', { open: 'never', outputFolder: 'playwright-report' }]],
  use: {
    baseURL: external ?? `http://localhost:${webPort}`,
    trace: 'retain-on-failure',
    actionTimeout: 30_000,
    navigationTimeout: 30_000,
    screenshot: 'only-on-failure',
    timezoneId: 'Asia/Kolkata',
    locale: 'en-IN',
  },
  // E2E_CHANNEL=msedge (or chrome) uses an installed browser instead of the bundled Chromium
  projects: [
    {
      name: 'chromium',
      use: {
        ...devices['Desktop Chrome'],
        ...(process.env.E2E_CHANNEL ? { channel: process.env.E2E_CHANNEL } : {}),
      },
    },
  ],
  webServer: external
    ? undefined
    : [
        {
          // Web servers start before globalSetup, so the database is rebuilt here first
          command: `${reset ? 'uv run python scripts/e2e_reset.py && ' : ''}uv run python manage.py runserver ${apiPort} --noreload --settings=config.settings.test`,
          cwd: '../backend',
          url: `http://localhost:${apiPort}/api/v1/health/`,
          env: { DATABASE_URL: databaseUrl },
          reuseExistingServer: false,
          timeout: 15 * 60_000, // includes rebuilding and seeding the database
        },
        {
          command: `npm run dev -- --port ${webPort} --strictPort`,
          url: `http://localhost:${webPort}`,
          env: { VITE_API_PROXY_TARGET: `http://localhost:${apiPort}` },
          reuseExistingServer: false,
          timeout: 120_000,
        },
      ],
});
