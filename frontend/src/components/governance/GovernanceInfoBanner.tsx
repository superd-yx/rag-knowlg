'use client';
import { Alert } from 'antd';
import type { AlertProps } from 'antd';

/**
 * 治理域统一说明提示框（浅灰 info Alert）
 *
 * 复现 PipelineTraceTab 的 info Alert 形态：type="info"、背景 rgb(232,234,240)、
 * 边框 rgb(214,218,228)。用于治理子页中不统一的说明性 Alert / div 提示，保证口径与视觉一致。
 * 可通过 style / 其它 AlertProps 覆盖默认样式。
 */
export default function GovernanceInfoBanner({ style, ...rest }: AlertProps) {
  return (
    <Alert
      type="info"
      showIcon
      style={{ marginBottom: 16, background: 'rgb(232, 234, 240)', borderColor: 'rgb(214, 218, 228)', ...style }}
      {...rest}
    />
  );
}