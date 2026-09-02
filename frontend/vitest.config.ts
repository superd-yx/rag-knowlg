import { defineConfig } from 'vitest/config';
import react from '@vitejs/plugin-react';
import path from 'path';

const COVERAGE_ON = process.env.VITEST_COVERAGE === '1';

export default defineConfig({
  plugins: [react()],
  test: {
    environment: 'jsdom',
    globals: true,
    setupFiles: ['./vitest.setup.ts'],
    css: false,
    // e2e 由 Playwright 单独跑，vitest 不收集（避免解析 @playwright/test 失败）
    exclude: ['node_modules/**', 'dist/**', 'e2e/**'],
    // CI 显式传 VITEST_COVERAGE=1 时启用覆盖率；否则整键省略，避免 Vitest 读 coverage.reporter 崩溃
    ...(COVERAGE_ON
      ? {
          coverage: {
            provider: 'v8' as const,
            reporter: ['text', 'html'],
            include: ['src/**/*.{ts,tsx}'],
            exclude: [
              'src/app/**/*.tsx',
              '**/*.d.ts',
              '**/__tests__/**',
              'src/lib/time.ts',
              'src/utils/errorMessage.ts',
            ],
            thresholds: {
              lines: 60,
              functions: 55,
              statements: 60,
              branches: 45,
            },
          },
        }
      : {}),
  },
  resolve: {
    alias: {
      '@': path.resolve(__dirname, './src'),
    },
  },
});