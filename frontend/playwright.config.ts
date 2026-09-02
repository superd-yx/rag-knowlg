import { defineConfig } from '@playwright/test';

/**
 * E2E 冒烟（Playwright）。运行前进入 frontend 目录：
 *   npm i -D @playwright/test && npx playwright install chromium
 *   启动应用后：npx playwright test
 * 说明：不写入 frontend/package.json，避免锁文件漂移影响 npm ci。
 */
export default defineConfig({
  testDir: './e2e',
  timeout: 30_000,
  retries: 0,
  use: {
    baseURL: process.env.E2E_BASE_URL || 'http://localhost',
    locale: 'zh-CN',
    trace: 'retain-on-failure',
  },
  projects: [{ name: 'chromium', use: { browserName: 'chromium' } }],
});