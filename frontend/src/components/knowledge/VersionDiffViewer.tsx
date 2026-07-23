'use client';
import React from 'react';

interface VersionDiffViewerProps {
  fromContent?: string | null;
  toContent?: string | null;
  diffLines?: string[];
  /** 可选：渲染空状态时显示的提示 */
  emptyText?: string;
}

/**
 * 版本差异展示组件（Task 14.2）
 * 不引入新依赖，自行解析 unified_diff 输出的行：
 *   - '+...' 绿色背景：新增行
 *   - '-...' 红色背景：删除行
 *   - '@@ ... @@' 灰色：差异块头部
 *   - 其他：上下文行
 */
export default function VersionDiffViewer({
  fromContent,
  toContent,
  diffLines,
  emptyText = '无差异',
}: VersionDiffViewerProps) {
  // 没有 diff_lines 时回退到双栏简单对比
  if ((!diffLines || diffLines.length === 0) && (fromContent == null) && (toContent == null)) {
    return <div style={{ color: '#999', padding: 16 }}>{emptyText}</div>;
  }

  const lines = diffLines && diffLines.length > 0
    ? diffLines
    : (() => {
        // 退化方案：按行拆分，简单标记
        const fromArr = (fromContent || '').split('\n');
        const toArr = (toContent || '').split('\n');
        const max = Math.max(fromArr.length, toArr.length);
        const out: string[] = [];
        for (let i = 0; i < max; i++) {
          const f = fromArr[i];
          const t = toArr[i];
          if (f === t) {
            out.push(' ' + (f ?? ''));
          } else {
            if (f !== undefined) out.push('-' + f);
            if (t !== undefined) out.push('+' + t);
          }
        }
        return out;
      })();

  return (
    <div
      style={{
        fontFamily: 'ui-monospace, SFMono-Regular, Menlo, Consolas, "Liberation Mono", monospace',
        fontSize: 12,
        lineHeight: '20px',
        background: '#fafafa',
        border: '1px solid #f0f0f0',
        borderRadius: 4,
        maxHeight: 480,
        overflow: 'auto',
      }}
    >
      {lines.map((line, idx) => {
        let bg = 'transparent';
        let color = '#333';
        let prefix = ' ';
        if (line.startsWith('+++') || line.startsWith('---')) {
          bg = '#f6f8fa';
          color = '#6a737d';
          prefix = '';
        } else if (line.startsWith('@@')) {
          bg = '#dbedff';
          color = '#0366d6';
          prefix = '';
        } else if (line.startsWith('+')) {
          bg = '#e6ffec';
          color = '#22863a';
          prefix = '+';
        } else if (line.startsWith('-')) {
          bg = '#ffebe9';
          color = '#cb2431';
          prefix = '-';
        }
        const text = prefix === '' ? line : line.slice(1);
        return (
          <div
            key={idx}
            style={{
              background: bg,
              color,
              padding: '0 8px',
              whiteSpace: 'pre-wrap',
              wordBreak: 'break-word',
              borderBottom: '1px solid #f5f5f5',
            }}
          >
            <span style={{ display: 'inline-block', width: 24, color: '#bbb', userSelect: 'none' }}>
              {prefix}
            </span>
            {text}
          </div>
        );
      })}
    </div>
  );
}
