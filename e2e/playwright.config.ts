import { defineConfig } from '@playwright/test';

/**
 * End-to-end test of a running PitchFund (dev servers, Docker, or a deployed server).
 *
 *   PF_BASE_URL          where the site runs            (default http://localhost:3000)
 *   PF_ADMIN_EMAIL       the bootstrap administrator    (default admin@apu.edu.my)
 *   PF_ADMIN_PASSWORD    their password                 (default Test1234, the local test value)
 *   PF_BROWSER_CHANNEL   installed browser to drive     (default chrome; msedge also works)
 *
 * It uses the browser already installed on the computer, so nothing large is downloaded.
 */
export default defineConfig({
  testDir: './tests',
  timeout: 20 * 60_000,
  expect: { timeout: 20_000 },
  fullyParallel: false,
  workers: 1,
  retries: 0,
  reporter: [['list'], ['html', { open: 'never', outputFolder: 'playwright-report' }]],
  outputDir: 'test-results',
  use: {
    baseURL: process.env.PF_BASE_URL ?? 'http://localhost:3000',
    channel: process.env.PF_BROWSER_CHANNEL ?? 'chrome',
    headless: process.env.PF_HEADED ? false : true,
    // Only for a local HTTPS test with a self-signed certificate (Caddy's own CA on localhost).
    ignoreHTTPSErrors: !!process.env.PF_IGNORE_HTTPS_ERRORS,
    viewport: { width: 1366, height: 860 },
    actionTimeout: 20_000,
    navigationTimeout: 45_000,
    trace: 'retain-on-failure',
    screenshot: 'only-on-failure',
  },
});
