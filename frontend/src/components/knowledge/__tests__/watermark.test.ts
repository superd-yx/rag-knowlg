import { describe, it, expect } from 'vitest';
import { buildWatermarkText, DLP_WATERMARK_ENABLED } from '../FilePreview';

describe('M4 DLP 动态水印', () => {
  it('buildWatermarkText 生成「显示名 时间 密级」内容', () => {
    const now = new Date(2026, 8, 10, 13, 5); // 2026-09-10 13:05
    expect(buildWatermarkText('张三', 'confidential', now)).toBe('张三 2026-09-10 13:05 密级:confidential');
  });

  it('buildWatermarkText 分钟/月/日补零', () => {
    const now = new Date(2026, 0, 2, 9, 7); // 2026-01-02 09:07
    expect(buildWatermarkText('李四', 'secret', now)).toBe('李四 2026-01-02 09:07 密级:secret');
  });

  it('水印开关默认开启（与后端 WATERMARK_ENABLED=True 对齐）', () => {
    expect(DLP_WATERMARK_ENABLED).toBe(true);
  });
});
