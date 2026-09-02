import { describe, it, expect, vi } from 'vitest';
import React from 'react';
import { render, screen } from '@testing-library/react';
import ApprovalTable from '../ApprovalTable';

// mock @/stores，避免依赖 zustand 真实状态
vi.mock('@/stores', () => ({
  useAuthStore: (selector: (s: { user: any }) => any) => selector({ user: null }),
}));

describe('ApprovalTable', () => {
  it('test_renders_table_headers', () => {
    render(<ApprovalTable dataSource={[]} loading={false} />);

    // 验证当前列标题（对齐 v2 改版：类型/标题/申请人/提交时间/优先级/状态/操作）
    const expects = ['类型', '标题', '申请人', '提交时间', '优先级', '状态', '操作'];
    for (const text of expects) {
      expect(screen.getByText(text)).toBeInTheDocument();
    }
  });
});
