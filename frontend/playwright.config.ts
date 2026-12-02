import { mkdtempSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { defineConfig, devices } from '@playwright/test';

// The e2e run starts the real backend with deterministic fakes (no key, no network, no quota)
// and a fresh SQLite file, plus the Vite dev server that proxies /api to it.
// Environment variables beat the repo-root .env in pydantic-settings, so a real key there is
// never used. The temp folder is created once, when Playwright loads this config.
const databasePath =
  process.env.E2E_DATABASE_PATH ?? join(mkdtempSync(join(tmpdir(), 'copilot-e2e-')), 'chat.db');

export default defineConfig({
  testDir: './e2e',
  fullyParallel: false,
  workers: 1,
  forbidOnly: !!process.env.CI,
  retries: process.env.CI ? 1 : 0,
  reporter: 'list',
  timeout: 30_000,
  use: {
    baseURL: 'http://localhost:5173',
    trace: 'retain-on-failure',
  },
  projects: [{ name: 'chromium', use: { ...devices['Desktop Chrome'] } }],
  webServer: [
    {
      command: 'uv run uvicorn app.main:app --host 127.0.0.1 --port 8000',
      cwd: '../backend',
      url: 'http://127.0.0.1:8000/api/chats',
      env: {
        LLM_PROVIDER: 'fake',
        CATALOG_PROVIDER: 'fake',
        DATABASE_PATH: databasePath,
      },
      // Never reuse a server that might run the real providers or the real database.
      reuseExistingServer: false,
      timeout: 120_000,
      stderr: 'pipe',
    },
    {
      command: 'npm run dev -- --strictPort',
      url: 'http://localhost:5173',
      reuseExistingServer: false,
      timeout: 120_000,
    },
  ],
});
