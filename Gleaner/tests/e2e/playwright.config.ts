import { defineConfig, devices } from '@playwright/test';
import { fileURLToPath } from 'node:url';
import { dirname, resolve } from 'node:path';

// Resolve everything relative to this config so the suite works on any
// checkout (it used to hardcode the maintainer's absolute path).
const HERE = dirname(fileURLToPath(import.meta.url));
const APP_ROOT = resolve(HERE, '..', '..');
const PYTHON = process.env.E2E_PYTHON ?? 'python';

const BASE = process.env.E2E_BASE_URL ?? 'http://localhost:8000';

export default defineConfig({
  testDir: '.',
  testMatch: /.*\.e2e\.ts$/,
  timeout: 30_000,
  fullyParallel: false,
  forbidOnly: !!process.env.CI,
  retries: process.env.CI ? 2 : 0,
  workers: 1,
  reporter: process.env.CI ? 'github' : 'list',
  use: {
    baseURL: BASE,
    headless: true,
    trace: 'retain-on-failure',
    screenshot: 'only-on-failure',
    video: 'retain-on-failure',
  },
  projects: [
    {
      name: 'chromium',
      use: {
        ...devices['Desktop Chrome'],
        baseURL: BASE,
        headless: true,
        launchOptions: {
          args: ['--disable-gpu', '--disable-software-rasterizer', '--no-zygote'],
        },
      },
    },
  ],
  webServer: {
      command: `cd "${APP_ROOT}" && ${PYTHON} -m uvicorn app.main:app --host 0.0.0.0 --port 8000`,
      url: 'http://localhost:8000/',
      reuseExistingServer: !process.env.CI,
      timeout: 30_000,
      env: {
        STORAGE_ROOT: resolve(APP_ROOT, 'test-storage'),
        USER_MASTER_KEY: 'abababababababababababababababababababababababababababababababab',
        USER_KEY_SALT: 's',
        SIGNING_SECRET: 'test-signing-secret',
        ADMIN_TOKEN: 'admin-secret',
        SMTP_HOST: 'localhost',
        PUBLIC_BASE_URL: 'http://localhost:8000',
        GOOGLE_CLIENT_ID: 'test-client-id',
        GOOGLE_CLIENT_SECRET: 'test-client-secret',
        GOOGLE_REDIRECT_URI: 'http://localhost:8000/auth/google/callback',
        SERVICE_ACCOUNT_FILE: 'service-account.json',
        SMTP_USER: 'test@example.com',
        SMTP_PASSWORD: 'test-pass',
        SMTP_FROM: 'noreply@example.com',
        SMTP_FROM_NAME: 'Gleaner',
      },
    },
});