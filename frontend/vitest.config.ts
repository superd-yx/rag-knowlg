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
    // CI 显式传 VITEST_COVERAGE=1 时启用覆盖率门禁；本地 npm test 保持快速
    coverage: COVERAGE_ON
      ? {
          provider: 'v8',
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
        }
      : undefined,
  },
  resolve: {
    alias: {
      '@': path.resolve(__dirname, './src'),
    },
  },
});